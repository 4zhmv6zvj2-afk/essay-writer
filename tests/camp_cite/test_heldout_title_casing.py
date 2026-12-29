"""Blind 60-title held-out regression suite for structural title casing and advisories."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from camp_cite import Contributor, PartialDate, SourceCard, SourceType, generate, to_sentence_case

_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "heldout_academic_titles.json"

_HELD_OUT_ORG_PHRASES = (
    "International Criminal Court",
    "Federal Reserve Board",
    "Truth and Reconciliation Commission",
    "National Health Service",
    "Environmental Protection Agency",
    "League of Nations",
    "Universal Postal Union",
    "National Science Foundation",
    "Economic and Social Council",
    "Ministry of Foreign Affairs of Japan",
    "African Union",
    "European Banks",
)


def _load_titles() -> list[dict[str, Any]]:
    data = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))
    return list(data["titles"])


def _generate_book(title: str, *, style_id: str = "apa7") -> tuple[str, tuple[str, ...]]:
    card = SourceCard(
        source_id="S1",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Smith", given="Ada"),),
        published_date=PartialDate(year=2024),
        title=title,
        publisher="Academic Press",
        publisher_place="London",
    )
    res = generate((card,), style_id=style_id)
    assert len(res.entries) == 1
    return res.entries[0].text, res.before_you_submit


@pytest.mark.parametrize(
    ("style_id", "expected_key"),
    [
        ("apa7", "expected_sentence_case"),
        ("harvard_ctr", "expected_sentence_case_ctr"),
        ("harvard_au", "expected_sentence_case_ctr"),
    ],
)
def test_heldout_categories_and_advisories(style_id: str, expected_key: str) -> None:
    titles = _load_titles()
    assert len(titles) == 60

    by_category: dict[str, list[tuple[dict[str, Any], bool, bool]]] = {}
    for item in titles:
        text, advisories = _generate_book(item["raw_title"], style_id=style_id)
        exact = item[expected_key] in text
        warned = bool(advisories)
        by_category.setdefault(item["category"], []).append((item, exact, warned))

    def _counts(category: str) -> tuple[int, int, int]:
        rows = by_category[category]
        exact_n = sum(1 for _, ok, _ in rows if ok)
        fail_n = len(rows) - exact_n
        fail_warned_n = sum(1 for _, ok, w in rows if not ok and w)
        return exact_n, fail_n, fail_warned_n

    gen_exact, _, _ = _counts("generic_plural_or_common_lookalikes")
    assert gen_exact == 10

    epo_exact, _, _ = _counts("possessive_and_eponyms")
    assert epo_exact >= 8

    sub_exact, sub_fail, sub_fail_warned = _counts("subtitles_and_abbreviations")
    assert sub_exact >= 8
    assert sub_fail_warned == sub_fail

    sci_exact, sci_fail, sci_fail_warned = _counts("scientific_medical_legal_designators")
    assert sci_exact >= 7
    assert sci_fail_warned == sci_fail

    org_exact, org_fail, org_fail_warned = _counts("multiword_org_common_words")
    assert org_exact == 0
    assert org_fail_warned == org_fail

    amb_rows = by_category["ambiguous_or_already_sentence_case"]
    for item, exact, _ in amb_rows:
        if item["id"] in {"amb-06", "amb-07", "amb-08", "amb-09", "amb-10"}:
            assert exact, f"{style_id}: {item['id']} was mangled"


def test_no_heldout_org_phrases_added_to_lexicons() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    proper_text = (repo_root / "src/camp_cite/proper_nouns.py").read_text(encoding="utf-8")
    lexicon_text = (repo_root / "src/camp_cite/_title_lexicon.py").read_text(encoding="utf-8")
    combined = f"{proper_text}\n{lexicon_text}".casefold()
    for phrase in _HELD_OUT_ORG_PHRASES:
        assert phrase.casefold() not in combined, f"Found hardcoded phrase: {phrase}"


def test_reviewer_examples_advisory_and_plural_guard() -> None:
    au_text, au_adv = _generate_book("The African Union and Climate Policy", style_id="apa7")
    assert "The African union and climate policy" in au_text
    assert au_adv
    assert any("African Union" in note for note in au_adv)

    eu_text, eu_adv = _generate_book("Asian Markets and European Banks", style_id="apa7")
    assert "Asian markets and European banks" in eu_text
    assert eu_adv == ()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "Comparison of S. Cerevisiae and E. Coli Growth Rates",
            "Comparison of S. cerevisiae and E. coli growth rates",
        ),
        (
            "Antimicrobial Effects of E. coli in Rural Water Systems",
            "Antimicrobial effects of E. coli in rural water systems",
        ),
        (
            "Methods (e.g., Linear Models) and Caveats (i.e., Bias) ca. 1990",
            "Methods (e.g., linear models) and caveats (i.e., bias) ca. 1990",
        ),
        (
            "Statutory Exceptions (viz. Transitional Rules) in Local Law",
            "Statutory exceptions (viz. transitional rules) in local law",
        ),
        (
            "Replicating Smith et al. on Urban Transit Ridership",
            "Replicating Smith et al. on urban transit ridership",
        ),
        (
            "Compliance With Chapter 3, Schedule 1, and Rule 12 of Annex II",
            "Compliance with Chapter 3, Schedule 1, and Rule 12 of Annex II",
        ),
        (
            "Memory B Cells and Human T Cells in Vaccine Responses",
            "Memory B cells and human T cells in vaccine responses",
        ),
        (
            "Fairness in A Level Field and What I Know About Policy",
            "Fairness in a level field and what I know about policy",
        ),
        (
            "Remarks by Sen. Clara Mercer and Gov. David Thorne on Transit",
            "Remarks by Sen. Clara Mercer and Gov. David Thorne on transit",
        ),
        (
            "Dissent of Justice Elena Kagan in Administrative Law",
            "Dissent of Justice Elena Kagan in administrative law",
        ),
        (
            "Social Justice Reform and Criminal Justice Policy Compared",
            "Social justice reform and criminal justice policy compared",
        ),
        (
            "Letters From Rev. Thomas Hale in St. Augustine: Parish Records",
            "Letters from Rev. Thomas Hale in St. Augustine: Parish records",
        ),
    ],
)
def test_structural_rules_and_negative_context_guards(raw: str, expected: str) -> None:
    assert to_sentence_case(raw) == expected
