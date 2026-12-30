"""Tests for placeholder stripping, lightweight source_origin, and Lean guardrail propagation."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

import camp_cite
from camp_cite.coerce import mapping_to_source_card, source_card_to_mapping
from camp_cite.model import Contributor, FieldProvenance, PartialDate, SourceCard, SourceType
from camp_cite.registry import get_style
from camp_cite.styles.harvard_ctr._lean_locator import locate_camp_cite_cli


def _has_live_cli() -> bool:
    if os.environ.get("CAMP_CITE_CLI_PATH"):
        return Path(os.environ["CAMP_CITE_CLI_PATH"]).is_file()
    return locate_camp_cite_cli() is not None


@pytest.mark.parametrize(
    "placeholder",
    [
        "unknown",
        "Unknown",
        "N/A",
        "n/a",
        "na",
        "TBD",
        "none",
        "Not Available",
        "not specified",
        "[unknown]",
        "[missing publisher]",
        "[Missing Year]",
        "?",
    ],
)
def test_placeholder_strings_normalize_to_absent_on_text_year_and_authors(
    placeholder: str,
) -> None:
    card = mapping_to_source_card(
        {
            "source_id": "S1",
            "source_type": "book",
            "authors": [placeholder],
            "year": placeholder,
            "title": placeholder,
            "publisher": placeholder,
            "container_title": placeholder,
        }
    )
    assert card.authors == ()
    assert card.published_date is None
    assert card.title == ""
    assert card.publisher == ""
    assert card.container_title == ""


def test_legitimate_anonymous_and_real_titles_are_never_stripped() -> None:
    anon_card = mapping_to_source_card(
        {
            "source_id": "S1",
            "source_type": "book",
            "authors": ["Anonymous", "Anon."],
            "year": "no date",
            "title": "Unknown Pleasures",
            "publisher": "None of the Above Press",
            "container_title": "Evaluating N/A responses in surveys",
        }
    )
    assert [c.family or c.literal for c in anon_card.authors] == ["Anonymous", "Anon."]
    assert anon_card.published_date is not None
    assert anon_card.published_date.status == "no_date"
    assert anon_card.title == "Unknown Pleasures"
    assert anon_card.publisher == "None of the Above Press"
    assert anon_card.container_title == "Evaluating N/A responses in surveys"

    soldier = mapping_to_source_card(
        {
            "source_id": "S2",
            "source_type": "book",
            "authors": ["Smith, Jane"],
            "year": "2024",
            "title": "The Unknown Soldier",
            "publisher": "Oxford University Press",
        }
    )
    assert soldier.title == "The Unknown Soldier"


def test_source_origin_coercion_and_roundtrip() -> None:
    for origin in ("crossref", "openalex", "pdf", "user_entered", "unverified"):
        card = mapping_to_source_card(
            {
                "source_id": "S1",
                "source_type": "journal_article",
                "authors": ["Smith, Jane"],
                "year": "2024",
                "title": "Urban Corridors",
                "container_title": "Transport Studies",
                "source_origin": origin,
            }
        )
        assert card.source_origin == origin
        mapped = source_card_to_mapping(card)
        assert mapped["source_origin"] == origin


@pytest.mark.skipif(not _has_live_cli(), reason="camp-cite-cli binary unavailable")
@pytest.mark.parametrize(
    ("style_id", "expected_section"),
    [
        ("harvard_ctr", "G2.1"),
        ("apa7", "10.1"),
        ("harvard_au", "unsw_journal"),
    ],
)
def test_lean_adapters_record_sections_and_generate_exposes_guardrails(
    style_id: str,
    expected_section: str,
) -> None:
    source: dict[str, Any] = {
        "source_id": "S1",
        "source_type": "journal_article",
        "authors": ["Smith, Jane"],
        "year": "2024",
        "title": "Urban Corridors",
        "container_title": "Transport Studies",
        "volume": "12",
        "issue": "3",
        "pages": "10-20",
        "source_origin": "crossref",
    }
    plugin = get_style(style_id)
    card = mapping_to_source_card(source)
    plan = plugin.plan_document([card])
    assert plan.extra["lean_sections_by_id"]["S1"] == expected_section

    res = camp_cite.generate([source], style_id=style_id)
    assert res.verdict == "ready"
    assert res.diagnostics == ()
    assert len(res.citations) == 1
    cit = res.citations[0]
    assert cit.style_id == style_id
    assert cit.section_rule_id == expected_section
    assert cit.verdict == "ready"
    assert cit.source_origin == "crossref"
    assert cit.missing_fields == ()
    assert cit.diagnostics == ()


@pytest.mark.skipif(not _has_live_cli(), reason="camp-cite-cli binary unavailable")
def test_placeholder_title_triggers_lean_needs_input_diagnostics() -> None:
    res = camp_cite.generate(
        [
            {
                "source_id": "S1",
                "source_type": "book",
                "authors": ["Smith, Jane"],
                "year": "unknown",
                "title": "N/A",
                "publisher": "[missing publisher]",
            }
        ],
        style_id="harvard_ctr",
    )
    assert res.verdict == "needs_input"
    assert any(d.code == "MISSING_TITLE" for d in res.diagnostics)
    assert len(res.citations) == 1
    cit = res.citations[0]
    assert cit.verdict == "needs_input"
    assert "title" in cit.missing_fields
    assert "year" in cit.missing_fields
    assert "publisher" in cit.missing_fields
    assert any(d.code == "MISSING_TITLE" for d in cit.diagnostics)


@pytest.mark.skipif(not _has_live_cli(), reason="camp-cite-cli binary unavailable")
def test_unverified_origin_and_inferred_core_fields_downgrade_to_needs_input() -> None:
    unverified_res = camp_cite.generate(
        [
            {
                "source_id": "S1",
                "source_type": "journal_article",
                "authors": ["Smith, Jane"],
                "year": "2024",
                "title": "Urban Corridors",
                "container_title": "Transport Studies",
                "volume": "12",
                "issue": "3",
                "pages": "10-20",
                "source_origin": "unverified",
            }
        ],
        style_id="harvard_ctr",
    )
    assert unverified_res.verdict == "needs_input"
    assert any(d.code == "UNVERIFIED_METADATA" for d in unverified_res.diagnostics)
    assert len(unverified_res.citations) == 1
    cit = unverified_res.citations[0]
    assert cit.verdict == "needs_input"
    assert cit.source_origin == "unverified"
    assert any(d.code == "UNVERIFIED_METADATA" for d in cit.diagnostics)
    assert any("unverified" in note.casefold() for note in unverified_res.before_you_submit)

    inferred_card = SourceCard(
        source_id="S2",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Smith", given="Jane"),),
        published_date=PartialDate(year=2024, status="published", raw="2024"),
        title="Urban Corridors",
        container_title="Transport Studies",
        volume="12",
        issue="3",
        pages="10-20",
        field_provenance={"title": FieldProvenance.INFERRED, "authors": FieldProvenance.INFERRED},
    )
    inferred_res = camp_cite.generate([inferred_card], style_id="apa7")
    assert inferred_res.verdict == "needs_input"
    assert any(d.code == "UNVERIFIED_METADATA" for d in inferred_res.diagnostics)
    assert inferred_res.citations[0].verdict == "needs_input"
    assert inferred_res.citations[0].source_origin == "unverified"


@pytest.mark.skipif(not _has_live_cli(), reason="camp-cite-cli binary unavailable")
def test_unsupported_section_returns_refused_payload_and_blocks_docx_write(
    tmp_path: Path,
) -> None:
    out_docx = tmp_path / "refused.docx"
    res = camp_cite.generate(
        [
            {
                "source_id": "U1",
                "source_type": "book",
                "authors": ["Smith, Jane"],
                "year": "2024",
                "title": "Unsupported Handbook Rule",
                "publisher": "Northbridge Press",
                "ctr_section": "G99.99",
            }
        ],
        style_id="harvard_ctr",
        output_docx=out_docx,
    )
    assert res.verdict == "refused"
    assert res.output_docx == ""
    assert not out_docx.exists()
    assert res.entries == ()
    assert any(d.code == "UNSUPPORTED_SECTION" for d in res.diagnostics)
    assert len(res.citations) == 1
    cit = res.citations[0]
    assert cit.source_id == "U1"
    assert cit.style_id == "harvard_ctr"
    assert cit.section_rule_id == "G99.99"
    assert cit.verdict == "refused"
    assert any(d.code == "UNSUPPORTED_SECTION" for d in cit.diagnostics)
