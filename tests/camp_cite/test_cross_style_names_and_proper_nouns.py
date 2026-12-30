"""Cross-style author naming, sorting, wire parity, and title-casing matrix tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from camp_cite import (
    Contributor,
    PartialDate,
    SourceCard,
    SourceType,
    generate,
    get_style,
    list_styles,
    mapping_to_source_card,
    source_card_to_mapping,
    to_sentence_case,
)
from camp_cite.styles.apa7._lean_fields import encode_apa_contributor
from camp_cite.styles.harvard_au._lean_fields import encode_harvard_au_contributor
from camp_cite.styles.harvard_ctr._lean_fields import encode_contributor_for_lean

FIXTURE_PATH = (
    Path(__file__).resolve().parents[1]
    / "fixtures"
    / "camp_cite"
    / "name_and_proper_noun_matrix.json"
)
_FIXTURE: dict[str, Any] = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
_STYLE_IDS: tuple[str, ...] = tuple(meta.style_id for meta in list_styles())
_WIRE_ENCODERS = {
    "apa7": encode_apa_contributor,
    "harvard_au": encode_harvard_au_contributor,
    "harvard_ctr": encode_contributor_for_lean,
}


def _make_book(title: str) -> SourceCard:
    return SourceCard(
        source_id="T1",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Smith", given="Ada"),),
        published_date=PartialDate(year=2024),
        title=title,
        publisher="Academic Press",
        publisher_place="London",
    )


@pytest.mark.parametrize("style_id", _STYLE_IDS)
@pytest.mark.parametrize("case", _FIXTURE["author_cases"], ids=lambda c: c["id"])
def test_cross_style_author_wire_parity_and_rendering(
    style_id: str,
    case: dict[str, Any],
) -> None:
    card = mapping_to_source_card(case["card"])
    assert len(card.authors) == 1
    encoded = _WIRE_ENCODERS[style_id](card.authors[0])
    assert encoded is not None
    expected_wire = case["expected_wire"]
    assert encoded["kind"] == "person"
    assert encoded["surname"] == expected_wire["surname"], (style_id, case["id"], encoded)
    assert encoded["initials"] == expected_wire["initials_by_style"][style_id], (
        style_id,
        case["id"],
        encoded,
    )
    assert encoded.get("particle") == expected_wire["particle"], (style_id, case["id"], encoded)
    assert encoded.get("suffix") == expected_wire["suffix"], (style_id, case["id"], encoded)
    assert bool(encoded.get("isStaticOrder", False)) is expected_wire["isStaticOrder"], (
        style_id,
        case["id"],
        encoded,
    )
    assert bool(encoded.get("isMononym", False)) is expected_wire["isMononym"], (
        style_id,
        case["id"],
        encoded,
    )

    result = generate((card,), style_id=style_id)
    assert result.verdict == "ready", (style_id, case["id"], result.diagnostics)
    assert len(result.entries) == 1
    assert len(result.citations) == 1
    expected = case["expected_by_style"][style_id]
    assert result.citations[0].parenthetical == expected["parenthetical"], (
        style_id,
        case["id"],
        result.citations[0],
    )
    assert result.citations[0].narrative == expected["narrative"], (
        style_id,
        case["id"],
        result.citations[0],
    )
    assert result.entries[0].text.startswith(expected["bib_prefix"]), (
        style_id,
        case["id"],
        result.entries[0].text,
    )

    round_tripped = mapping_to_source_card(source_card_to_mapping(card))
    assert _WIRE_ENCODERS[style_id](round_tripped.authors[0]) == encoded, (
        style_id,
        case["id"],
    )


@pytest.mark.parametrize("style_id", _STYLE_IDS)
def test_cross_style_alphabetical_sort_order(style_id: str) -> None:
    suite = _FIXTURE["sort_order_suite"]
    cards = tuple(mapping_to_source_card(item) for item in suite["cards"])
    result = generate(cards, style_id=style_id)
    assert result.verdict == "ready", (style_id, result.diagnostics)
    actual_order = [entry.source_id for entry in result.entries]
    assert actual_order == suite["expected_order_by_style"][style_id], (
        style_id,
        actual_order,
    )


@pytest.mark.parametrize("style_id", _STYLE_IDS)
def test_static_ordering_authors_skipped_in_initial_disambiguation(style_id: str) -> None:
    plugin = get_style(style_id)
    chen_b = SourceCard(
        source_id="chen_b",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Chen", given="Bao-Jun", static_ordering=True),),
        published_date=PartialDate(year=2024),
        title="Rail network planning",
        publisher="Northbridge Press",
        publisher_place="Taipei",
    )
    chen_w = SourceCard(
        source_id="chen_w",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Chen", given="Wei-Lin", static_ordering=True),),
        published_date=PartialDate(year=2024),
        title="Freight corridor design",
        publisher="Northbridge Press",
        publisher_place="Taipei",
    )
    literal_label = "C Wei" if style_id == "harvard_au" else "C. Wei"
    static_looks_like_inits = SourceCard(
        source_id="static_init_guard",
        source_type=SourceType.BOOK,
        authors=(
            Contributor(
                family="Wei",
                given="Chen",
                literal=literal_label,
                static_ordering=True,
            ),
        ),
        published_date=PartialDate(year=2024),
        title="Coastal basin hydrology",
        publisher="Northbridge Press",
        publisher_place="Taipei",
    )
    plan = plugin.plan_document((chen_b, chen_w, static_looks_like_inits))
    assert plan.author_initial_disambiguation == frozenset(), (
        style_id,
        plan.author_initial_disambiguation,
    )


@pytest.mark.parametrize("case", _FIXTURE["title_casing_cases"], ids=lambda c: c["id"])
def test_to_sentence_case_matrix_positive_and_negative_guards(case: dict[str, Any]) -> None:
    raw = case["raw_title"]
    assert to_sentence_case(raw, capitalize_after_colon=True) == case["expected_sentence_apa"]
    assert to_sentence_case(raw, capitalize_after_colon=False) == case["expected_sentence_ctr"]


@pytest.mark.parametrize("style_id", _STYLE_IDS)
@pytest.mark.parametrize("case", _FIXTURE["title_casing_cases"], ids=lambda c: c["id"])
def test_cross_style_title_casing_and_advisories(
    style_id: str,
    case: dict[str, Any],
) -> None:
    expected = (
        case["expected_sentence_apa"] if style_id == "apa7" else case["expected_sentence_ctr"]
    )
    result = generate((_make_book(case["raw_title"]),), style_id=style_id)
    assert result.verdict == "ready", (style_id, case["id"], result.diagnostics)
    assert expected in result.entries[0].text, (style_id, case["id"], result.entries[0].text)
    if case["expect_zero_advisories"]:
        assert result.before_you_submit == (), (
            style_id,
            case["id"],
            result.before_you_submit,
        )
