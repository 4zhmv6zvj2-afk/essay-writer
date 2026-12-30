"""Style-agnostic tests for corporate-author detection and rendering across all registered styles."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import camp_cite
from camp_cite import _org_names, generate, list_styles, mapping_to_source_card
from camp_cite.names import KNOWN_ORGANISATIONS, is_organisation_name, split_natural_person_parts
from essay_writer.citations.pdf_cite_extract import extract_metadata_from_pages

FIXTURE_PATH = (
    Path(__file__).resolve().parents[1]
    / "fixtures"
    / "camp_cite"
    / "pdf_verso_and_corporate_authors.json"
)
_FIXTURE_DATA: dict[str, Any] = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
_STYLE_IDS: tuple[str, ...] = tuple(meta.style_id for meta in list_styles())


def test_org_names_module_reexported_from_camp_cite_names() -> None:
    assert is_organisation_name is _org_names.is_organisation_name
    assert KNOWN_ORGANISATIONS is _org_names.KNOWN_ORGANISATIONS
    assert len(_STYLE_IDS) >= 3


@pytest.mark.parametrize("case", _FIXTURE_DATA["corporate_authors"], ids=lambda c: c["name"])
def test_corporate_authors_detected_and_not_split_as_people(case: dict[str, Any]) -> None:
    name = case["name"]
    assert is_organisation_name(name) is True, name
    assert split_natural_person_parts(name) is None, name
    card = mapping_to_source_card(
        {
            "source_id": "corp1",
            "source_type": "report",
            "authors": [name],
            "year": "2023",
            "title": "National coastal adaptation framework",
            "publisher": "Policy Press",
        }
    )
    assert len(card.authors) == 1
    assert card.authors[0].is_organisation is True
    assert card.authors[0].literal == name


@pytest.mark.parametrize(
    "case",
    _FIXTURE_DATA["personal_names_with_tricky_surnames"],
    ids=lambda c: c["name"],
)
def test_personal_names_with_org_like_surnames_remain_persons(case: dict[str, Any]) -> None:
    name = case["name"]
    expected_family = case["expected_family"]
    expected_given = case["expected_given"]
    assert is_organisation_name(name) is False, name
    assert is_organisation_name(f"{expected_family}, {expected_given}") is False, name
    assert is_organisation_name(f"{expected_family}, {expected_given[0]}.") is False, name
    parts = split_natural_person_parts(name)
    assert parts == (expected_family, expected_given, ""), name
    card = mapping_to_source_card(
        {
            "source_id": "p1",
            "source_type": "book",
            "authors": [name],
            "year": "2023",
            "title": "Municipal drainage design",
            "publisher": "Northbridge Press",
        }
    )
    assert len(card.authors) == 1
    assert card.authors[0].is_organisation is False
    assert card.authors[0].family == expected_family
    assert card.authors[0].given == expected_given


@pytest.mark.parametrize("style_id", _STYLE_IDS)
def test_corporate_authors_never_invert_across_all_registered_styles(style_id: str) -> None:
    cases = _FIXTURE_DATA["corporate_authors"]
    assert cases
    for case in cases:
        name = case["name"]
        res = generate(
            [
                {
                    "source_id": "corp1",
                    "source_type": "report",
                    "authors": [name],
                    "year": "2023",
                    "title": "Regional resilience review",
                    "publisher": "Policy Press",
                }
            ],
            style_id=style_id,
        )
        entry_text = res.entries[0].text
        in_text = res.citations[0].parenthetical
        assert entry_text.startswith(name), (style_id, name, entry_text)
        assert name in in_text, (style_id, name, in_text)
        for bad in case["forbidden_inverted"]:
            assert bad not in entry_text, (style_id, name, bad, entry_text)
            assert bad not in in_text, (style_id, name, bad, in_text)


@pytest.mark.parametrize("style_id", _STYLE_IDS)
def test_tricky_surname_persons_invert_normally_across_all_registered_styles(
    style_id: str,
) -> None:
    cases = _FIXTURE_DATA["personal_names_with_tricky_surnames"]
    assert cases
    for case in cases:
        name = case["name"]
        family = case["expected_family"]
        initial = case["expected_given"][0]
        res = generate(
            [
                {
                    "source_id": "p1",
                    "source_type": "book",
                    "authors": [name],
                    "year": "2023",
                    "title": "Coastal planning methods",
                    "publisher": "Northbridge Press",
                }
            ],
            style_id=style_id,
        )
        entry_text = res.entries[0].text
        in_text = res.citations[0].parenthetical
        assert entry_text.startswith(f"{family}, {initial}"), (style_id, name, entry_text)
        assert not entry_text.startswith(name), (style_id, name, entry_text)
        assert family in in_text and case["expected_given"] not in in_text, (
            style_id,
            name,
            in_text,
        )


@pytest.mark.parametrize("style_id", _STYLE_IDS)
def test_pdf_extracted_corporate_authors_render_uninverted_in_all_styles(style_id: str) -> None:
    for org_name, pages in (
        (
            "World Health Organization",
            [
                "Global Air Quality Guidelines\nWorld Health Organization\n",
                "Geneva: World Health Organization, 2021.\nISBN 978-92-4-003422-8\n",
            ],
        ),
        (
            "Ministry of Transport",
            [
                "Ministry of Transport\nNational Freight Strategy\nPolicy Brief\n2023\n",
            ],
        ),
        (
            "OECD",
            [
                "Regional Investment Review\nOECD\nResearch Report\n2024\n",
            ],
        ),
        (
            "Australian Bureau of Statistics",
            [
                "Coastal Population Trends\nAustralian Bureau of Statistics\nTechnical Report\n2023\n",
            ],
        ),
    ):
        preview = extract_metadata_from_pages(pages)
        assert preview["authors"] == [org_name], (org_name, preview)
        card = mapping_to_source_card({"source_id": "pdf_org", **preview})
        assert card.authors[0].is_organisation is True, (org_name, card.authors)
        res = camp_cite.generate([card], style_id=style_id)
        assert res.entries[0].text.startswith(org_name), (style_id, org_name, res.entries[0].text)
        assert org_name in res.citations[0].parenthetical, (
            style_id,
            org_name,
            res.citations[0].parenthetical,
        )
