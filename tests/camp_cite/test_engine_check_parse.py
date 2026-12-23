"""Direct unit tests for Camp Cite check-mode parsing, splitting, formatting, and matching."""

from __future__ import annotations

import pytest

from camp_cite import _engine_check_parse as ecp
from camp_cite import engine
from camp_cite.docx_io import DocxParagraph
from camp_cite.model import CheckIssue, TextRun
from camp_cite.registry import get_style
from camp_cite.styles.base import (
    ExtractedCitationInfo,
    InTextCheckContext,
    ParsedReferenceInfo,
)


def _para(text: str, *, index: int = 0, runs: tuple[TextRun, ...] | None = None) -> DocxParagraph:
    return DocxParagraph(
        index=index, text=text, runs=runs if runs is not None else (TextRun(text),)
    )


def test_reexport_identity_on_engine() -> None:
    for name in (
        "_is_legal_reference",
        "_extract_citations_from_paragraph",
        "_parse_reference_line",
        "_check_in_text_citation",
        "_check_reference_formatting",
        "_reference_matches_citation",
        "_split_plain_text_draft",
        "_split_plain_text_preserving_appendix",
    ):
        assert getattr(engine, name) is getattr(ecp, name)


def test_normalize_year_token_maps_forthcoming_to_in_press() -> None:
    assert ecp._normalize_year_token("2021a") == ("2021a", "dated", 2021)
    assert ecp._normalize_year_token("forthcoming") == ("forthcoming", "in_press", None)
    assert ecp._normalize_year_token("n.d.") == ("nd", "no_date", None)


@pytest.mark.parametrize(
    ("after_yr", "expected"),
    [
        ("", []),
        (" p. 12", []),
        (", 2022b, n.d.-b, p. 4", ["2022b", "n.d.-b"]),
        (", 2020, 2021a", ["2020", "2021a"]),
    ],
)
def test_extract_collapsed_extra_years(after_yr: str, expected: list[str]) -> None:
    assert ecp._extract_collapsed_extra_years(after_yr) == expected


def test_extract_citations_from_paragraph_narrative_and_parenthetical() -> None:
    text = (
        'Smith (2020a, 2020b, p. 14) argues this. "Quoted Jones (2019)." '
        "World Health Organization (WHO, 2021) concurred "
        "(see Lee, 2018; Brown, 2017, as cited in Patel, 2023, p. 9; "
        "Migration Act 1958 (Cth), s. 5)."
    )
    cits = ecp._extract_citations_from_paragraph(
        text,
        "Body p.1",
        known_yearless_keys=frozenset({"equality act"}),
    )

    narrative = [
        (c.author_text, c.year_norm, c.locator_raw, c.is_collapsed_continuation)
        for c in cits
        if c.form == "narrative"
    ]
    assert narrative == [
        ("Smith", "2020a", "", False),
        ("Smith", "2020b", "p. 14", True),
        ("World Health Organization", "2021", "", False),
    ]

    paren = [
        (c.author_text, c.year_norm, c.locator_raw, c.is_secondary, c.secondary_connector)
        for c in cits
        if c.form == "parenthetical"
    ]
    assert paren == [
        ("Lee", "2018", "", False, ""),
        ("Patel", "2023", "p. 9", True, "as cited in"),
        ("Migration Act", "1958", "", False, ""),
    ]


def test_extract_citations_from_paragraph_yearless_statute() -> None:
    cits = ecp._extract_citations_from_paragraph(
        "Under the Act (Equality Act, s. 4) relief applies.",
        "Body p.2",
        known_yearless_keys=frozenset({"equality act"}),
    )
    assert len(cits) == 1
    assert cits[0].author_text == "Equality Act"
    assert cits[0].lead_key == "equality act"
    assert cits[0].year_norm == ""


def test_extract_legal_ref_slot_and_year_variants() -> None:
    quoted = "'R (Miller) v Prime Minister' [2019] UKSC 41 (24 September 2019). Available at: https://example.org/2025."
    slot, yr, alts = ecp._extract_legal_ref_slot_and_year(quoted)
    assert slot == "'R (Miller) v Prime Minister'"
    assert yr == "2019"
    assert alts == ()

    unquoted = "Donoghue v Stevenson [1932] AC 562 (House of Lords 1933) (Accessed: 2026)"
    slot2, yr2, alts2 = ecp._extract_legal_ref_slot_and_year(unquoted)
    assert slot2 == "Donoghue v Stevenson"
    assert yr2 == "1933"
    assert alts2 == ("1932",)

    statute = "Privacy Act 1988 (Cth), s. 13."
    slot3, yr3, alts3 = ecp._extract_legal_ref_slot_and_year(statute)
    assert slot3 == "Privacy Act 1988"
    assert yr3 == "1988"
    assert alts3 == ()


def test_split_reference_with_fallback_and_parse_reference_line() -> None:
    apa = get_style("apa7")
    ctr_ref = "Smith, J. (2020) 'Title', Journal of Tests, 1(2), pp. 3-4."
    assert ecp._split_reference_with_fallback(ctr_ref, plugin=apa) is not None

    parsed_legal = ecp._parse_reference_line(
        _para("'R (Miller) v Prime Minister' [2019] UKSC 41."),
        index=0,
        plugin=apa,
    )
    assert parsed_legal.year_norm == "2019"
    assert parsed_legal.date_status == "dated"
    assert parsed_legal.location == "References entry #1"

    parsed_org = ecp._parse_reference_line(
        _para(
            "World Health Organization. (2021). Global report.",
            runs=(
                TextRun("World Health Organization. (2021). "),
                TextRun("Global report", italic=True),
                TextRun("."),
            ),
        ),
        index=1,
        plugin=apa,
    )
    assert parsed_org.is_corporate_author is True
    assert parsed_org.has_italics is True
    assert parsed_org.year_norm == "2021"


def test_check_in_text_citation_and_reference_formatting() -> None:
    apa = get_style("apa7")
    ctx = InTextCheckContext()
    issues: list[CheckIssue] = []

    double_cit = ExtractedCitationInfo(
        raw="(Smith,, 2020)",
        form="parenthetical",
        author_text="Smith",
        lead_key="smith",
        year_norm="2020",
        year_raw="2020",
        locator_raw="",
        location="Body p.1",
    )
    ecp._check_in_text_citation(double_cit, plugin=apa, context=ctx, issues=issues)
    assert any(i.code == "double-punctuation" for i in issues)

    cont_issues: list[CheckIssue] = []
    cont_cit = ExtractedCitationInfo(
        raw="(Smith,, 2020, 2021)",
        form="parenthetical",
        author_text="Smith",
        lead_key="smith",
        year_norm="2021",
        year_raw="2021",
        locator_raw="",
        location="Body p.1",
        is_collapsed_continuation=True,
    )
    ecp._check_in_text_citation(cont_cit, plugin=apa, context=ctx, issues=cont_issues)
    assert not any(i.code == "double-punctuation" for i in cont_issues)

    missing_ref = ParsedReferenceInfo(
        index=0,
        raw="Smith, A.. Title.",
        author_slot="Smith, A.",
        after_date="Title.",
        lead_key="smith",
        org_acronym="",
        year_raw="",
        year_norm="",
        date_status="no_date",
        date_year_int=None,
        has_italics=False,
        location="References entry #1",
    )
    ref_issues: list[CheckIssue] = []
    ecp._check_reference_formatting(missing_ref, plugin=apa, from_docx=True, issues=ref_issues)
    codes = {i.code for i in ref_issues}
    assert {"double-punctuation", "ref-missing-italics", "ref-missing-year"} <= codes

    legal_ref = ParsedReferenceInfo(
        index=1,
        raw="'R v Smith' [2019] UKSC 41.",
        author_slot="'R v Smith'",
        after_date="",
        lead_key="r v smith",
        org_acronym="",
        year_raw="",
        year_norm="",
        date_status="no_date",
        date_year_int=None,
        has_italics=True,
        location="References entry #2",
    )
    legal_issues: list[CheckIssue] = []
    ecp._check_reference_formatting(legal_ref, plugin=apa, from_docx=True, issues=legal_issues)
    assert not any(i.code == "ref-missing-year" for i in legal_issues)


def test_reference_matches_citation_cases() -> None:
    org_ref = ParsedReferenceInfo(
        index=0,
        raw="World Health Organization. (2021). Report.",
        author_slot="World Health Organization",
        after_date="Report.",
        lead_key="world health organization",
        org_acronym="who",
        year_raw="2021",
        year_norm="2021",
        date_status="year",
        date_year_int=2021,
        has_italics=True,
        location="References entry #1",
        alt_year_norms=("2020",),
    )
    who_cit = ExtractedCitationInfo(
        raw="(WHO, 2021)",
        form="parenthetical",
        author_text="WHO",
        lead_key="who",
        year_norm="2021",
        year_raw="2021",
        locator_raw="",
        location="Body p.1",
    )
    alt_cit = ExtractedCitationInfo(
        raw="(WHO, 2020)",
        form="parenthetical",
        author_text="WHO",
        lead_key="who",
        year_norm="2020",
        year_raw="2020",
        locator_raw="",
        location="Body p.1",
    )
    miss_cit = ExtractedCitationInfo(
        raw="(WHO, 2019)",
        form="parenthetical",
        author_text="WHO",
        lead_key="who",
        year_norm="2019",
        year_raw="2019",
        locator_raw="",
        location="Body p.1",
    )
    assert ecp._reference_matches_citation(org_ref, who_cit) is True
    assert ecp._reference_matches_citation(org_ref, alt_cit) is True
    assert ecp._reference_matches_citation(org_ref, miss_cit) is False

    statute_ref = ParsedReferenceInfo(
        index=1,
        raw="Equality Act 2010, c. 15.",
        author_slot="Equality Act 2010",
        after_date="",
        lead_key="equality act 2010",
        org_acronym="",
        year_raw="2010",
        year_norm="2010",
        date_status="year",
        date_year_int=2010,
        has_italics=False,
        location="References entry #2",
    )
    statute_cit = ExtractedCitationInfo(
        raw="(Equality Act 2010)",
        form="parenthetical",
        author_text="Equality Act",
        lead_key="equality act",
        year_norm="2010",
        year_raw="2010",
        locator_raw="",
        location="Body p.1",
    )
    assert ecp._reference_matches_citation(statute_ref, statute_cit) is True
    assert (
        ecp._reference_matches_citation(
            statute_ref,
            ExtractedCitationInfo(
                raw="(, 2010)",
                form="parenthetical",
                author_text="",
                lead_key="",
                year_norm="2010",
                year_raw="2010",
                locator_raw="",
                location="Body p.1",
            ),
        )
        is False
    )


def test_split_plain_text_preserving_appendix_and_draft() -> None:
    draft = "Intro.\n\nReferences\nSmith (2020). Study.\nAppendix A\nTable notes."
    body, refs, heading, post_ref = ecp._split_plain_text_preserving_appendix(draft)
    body2, refs2, heading2, post_count = ecp._split_plain_text_draft(draft)
    assert body == body2
    assert refs == refs2
    assert heading == heading2 == "References"
    assert post_ref == ["Appendix A", "Table notes."]
    assert post_count == 2
