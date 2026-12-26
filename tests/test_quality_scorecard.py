"""Deterministic offline quality scorecard over synthetic fixtures and edge cases."""

from __future__ import annotations

from pathlib import Path

import pytest

from essay_writer.brief.referencing_detect import detect_referencing_styles
from essay_writer.citations.pdf_extract import extract_pdf_pages
from essay_writer.citations.textutil import word_band_from_brief_text
from essay_writer.citations.writer_markers import check_writer_text
from essay_writer.domain.ir import ManuscriptIR
from essay_writer.domain.manuscript_codec import parse_section_markdown, quote_appears_in_text
from essay_writer.domain.quote_grounding import (
    ends_with_question_polarity_flip,
    gap_excises_negation,
    has_preceding_negation_cue,
)
from essay_writer.domain.stylometry import audit_stylometry, standard_profile

FIXTURES = Path(__file__).resolve().parent / "fixtures"
COMPAT_PDF = FIXTURES / "compat" / "v0_20_5" / "sources" / "smith-2024.pdf"


def _audit_prose(text: str, *, sequence_id: str = "CMP7001-1") -> list[str]:
    section = parse_section_markdown(
        section_id="sec-1",
        heading="Analysis",
        body_markdown=text,
        heading_locked=False,
    )
    manuscript = ManuscriptIR(
        sequence_id=sequence_id,
        revision=1,
        contract_sha256="",
        evidence_sha256="",
        title="Scorecard Draft",
        sections=(section,),
    )
    return [finding.code for finding in audit_stylometry(manuscript, standard_profile())]


def test_brief_word_band_parsing_scorecard() -> None:
    synth_brief = (FIXTURES / "synth-mark-brief-v1.md").read_text(encoding="utf-8")
    assert word_band_from_brief_text(synth_brief) == {
        "min": 3600,
        "max": 4400,
        "limit": 4000,
        "tolerance": 0.1,
    }
    assert word_band_from_brief_text("Word count: 2000-2500 words.") == {
        "min": 2000,
        "max": 2500,
        "limit": 2500,
        "tolerance": 0.0,
    }
    assert word_band_from_brief_text("") == {}


@pytest.mark.parametrize(
    ("brief_text", "expected_detected", "expected_recommended", "expected_mismatch"),
    [
        (
            "Use Cite Them Right Harvard referencing throughout.",
            ["harvard_ctr"],
            "harvard_ctr",
            None,
        ),
        (
            "Follow the Australian Harvard referencing guide (AGPS).",
            ["harvard_au"],
            "harvard_au",
            None,
        ),
        ("Format all citations in APA 7th edition.", ["apa7"], "apa7", None),
        ("Use APA 6th edition referencing.", ["APA 6th"], "apa7", "APA 6th"),
    ],
)
def test_referencing_style_detection_scorecard(
    brief_text: str,
    expected_detected: list[str],
    expected_recommended: str,
    expected_mismatch: str | None,
) -> None:
    detected = detect_referencing_styles(brief_text)
    assert detected["detected_styles"] == expected_detected
    assert detected["recommended_style"] == expected_recommended
    assert detected["edition_mismatch"] == expected_mismatch
    assert detected["style_conflict"] is False


def test_synth_brief_referencing_default() -> None:
    synth_brief = (FIXTURES / "synth-mark-brief-v1.md").read_text(encoding="utf-8")
    detected = detect_referencing_styles(synth_brief)
    assert detected["detected_styles"] == []
    assert detected["recommended_style"] == "harvard_ctr"
    assert detected["style_conflict"] is False
    assert detected["edition_mismatch"] is None


def test_marker_and_stylometry_separate_strong_from_broken_fixture() -> None:
    strong = (FIXTURES / "okavango-strong-v1.md").read_text(encoding="utf-8")
    broken = (FIXTURES / "first-draft-broken-v1.md").read_text(encoding="utf-8")

    assert check_writer_text(strong, []) is None
    assert _audit_prose(strong, sequence_id="PHIL5001HK-1") == []

    issue = check_writer_text(broken, [])
    assert issue is not None
    assert issue.code == "author-year"
    assert len(issue.found) == 4

    broken_flags = _audit_prose(broken, sequence_id="MOD4401ZZ-1")
    assert "stylometry-uniform-cadence" in broken_flags
    assert "stylometry-long-wall-paragraph" in broken_flags


def test_stylometry_flags_ai_boilerplate_and_clears_plain_prose() -> None:
    ai_boilerplate = (
        "Furthermore, it is important to note that this study delves into the intricate tapestry "
        "of modern governance. Moreover, it is essential to recognize the pivotal role played by "
        "stakeholders in fostering a holistic paradigm shift. In conclusion, it is worth noting "
        "that these findings underscore the transformative potential of sustainable frameworks."
    )
    plain_prose = (
        "Local councils set parking fees to ease traffic near busy stations. "
        "Bus routes changed after the first year because evening passengers grew sharply. "
        "Some shops lost short-stay visits, while longer trips moved to rail."
    )

    ai_flags = _audit_prose(ai_boilerplate)
    assert "stylometry-rlhf-crutches" in ai_flags
    assert _audit_prose(plain_prose) == []


def test_pdf_quote_grounding_and_polarity_guards() -> None:
    pages = extract_pdf_pages(COMPAT_PDF.read_bytes())
    assert len(pages) == 3
    page_12 = pages[0]
    page_13 = pages[1]

    verbatim = "Read latency dropped by 24 percent after introducing lease-based invalidation."
    altered_number = (
        "Read latency dropped by 42 percent after introducing lease-based invalidation."
    )
    unprinted = "Write throughput doubled under heavy contention."

    assert quote_appears_in_text(verbatim, page_12) is True
    assert quote_appears_in_text(altered_number, page_12) is False
    assert quote_appears_in_text(unprinted, page_12) is False
    assert quote_appears_in_text(verbatim, page_13) is False

    negated_source = "The trial did not show faster recovery across outer nodes."
    excerpt = "show faster recovery"
    pos = negated_source.index(excerpt)
    assert has_preceding_negation_cue(negated_source, pos, excerpt) is True
    assert has_preceding_negation_cue("The trial did show faster recovery.", 14, excerpt) is False

    assert gap_excises_negation("did not significantly", "policy reduced costs") is True
    assert gap_excises_negation("across all urban zones", "policy reduced costs") is False

    question_source = "Does lease renewal cut latency?"
    assert (
        ends_with_question_polarity_flip(
            question_source, len(question_source) - 1, "lease renewal cut latency."
        )
        is True
    )
    assert (
        ends_with_question_polarity_flip(
            "Lease renewal cuts latency.", 26, "lease renewal cuts latency."
        )
        is False
    )
    assert (
        ends_with_question_polarity_flip(
            "Does lease renewal cut latency in practice?", 30, "lease renewal cut latency."
        )
        is True
    )
    assert (
        ends_with_question_polarity_flip(
            "Does carbon pricing reduce emissions?", 36, "carbon pricing reduce emissions"
        )
        is True
    )
    assert has_preceding_negation_cue("in case no.4, latency fell.", 14, "latency fell.") is False
    assert (
        has_preceding_negation_cue("no savings occurred: costs rose.", 21, "costs rose.") is False
    )
    assert (
        has_preceding_negation_cue("the trial rarely improved recovery.", 17, "improved recovery.")
        is True
    )
    assert gap_excises_negation("fails to reliably", "protocol improves outcomes") is True
