"""Synthetic paired positive + adversarial negative regressions for Wave-2 PDF folios
and strictly punctuation-attached humanities footnote superscripts.

Covers six real-world open-access publisher PDF edge cases without third-party files:
1. Constant publisher watermark/logo rejection (Springer '123' across pages).
2. Exact-total 'N of M' preference on MDPI edge lines with embedded-figure 'N of M'.
3. Publisher cover-sheet handling (JSTOR anti-fabrication guard; IOP page-1 & year recovery).
4. Squeezed Word-PDF 'Page2of 36' / 'Page3 of36' and trailing-digit header 'Issue 3 116'.
5. Standalone bracketed edge folios '[2]'..'[13]' & unnumbered table-score rejection
   ('Middle 85', 'Lower 80').
6. Strictly punctuation-attached footnote superscript fallback ('account.”12 On',
   'interpretation.20 They') with strict anti-fabrication guardrails on decimals,
   abbreviations, thousands separators, statistics, and dropped negations.
"""

from __future__ import annotations

import time
from pathlib import Path

from helpers import make_standard_pdf

from essay_writer.citations.cite_open import open_for_citation
from essay_writer.citations.pdf_folio_extract import extract_page_of as _extract_page_of
from essay_writer.citations.pdf_folio_verify import printed_numbers as _printed_numbers
from essay_writer.citations.pdf_metadata import publication_year
from essay_writer.domain.ir import (
    EvidenceCatalog,
    EvidenceRecord,
    ManuscriptIR,
    SectionIR,
    SentenceUnit,
)
from essay_writer.domain.manuscript_codec import (
    parse_section_markdown,
    quote_appears_in_text,
)
from essay_writer.engine.gates import run_unified_gates


def _make_manuscript(body_markdown: str, *, single_unit: bool = False) -> ManuscriptIR:
    if single_unit:
        section = SectionIR(
            section_id="sec-1",
            heading="Analysis",
            heading_locked_by_outline=False,
            paragraphs=(
                (
                    SentenceUnit(
                        sentence_id="sec-1-p1-s1",
                        text=body_markdown,
                        origin="assistant",
                    ),
                ),
            ),
        )
    else:
        section = parse_section_markdown(
            section_id="sec-1",
            heading="Analysis",
            body_markdown=body_markdown,
            heading_locked=False,
        )
    return ManuscriptIR(
        sequence_id="MOD2004AA-1",
        revision=1,
        contract_sha256="",
        evidence_sha256="",
        title="Wave 2 Folio and Footnote Verification Draft",
        sections=(section,),
    )


def _run_citation_gates(
    body_markdown: str,
    *,
    printed_pages: tuple[str, ...],
    source_text: str | None = None,
    edge_stripped_text: str | None = None,
    single_unit: bool = False,
) -> list[str]:
    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Synthetic Academic Source",
                authors=("Smith, A.",),
                year="2022",
                locator="sources/paper.pdf",
                printed_pages=printed_pages,
            ),
        )
    )
    source_texts = {"S1": source_text} if source_text is not None else None
    edge_texts = {"S1": edge_stripped_text} if edge_stripped_text is not None else None
    report = run_unified_gates(
        _make_manuscript(body_markdown, single_unit=single_unit),
        evidence=evidence,
        source_texts_by_id=source_texts,
        edge_stripped_source_texts_by_id=edge_texts,
        use_default_stylometry_profile=False,
    )
    return [f.code for f in report.blockers if f.gate_group == "citation"]


# ---------------------------------------------------------------------------
# 1. Constant publisher watermark/logo rejection (Springer '123')
# ---------------------------------------------------------------------------


def test_springer_constant_logo_123_rejected_and_true_spine_recovered(tmp_path: Path) -> None:
    """Springer '123' repeating on every page is stripped so true pages 19..49 pass and p. 123 fails."""
    # Case A: '123' at bottom edge on all 31 pages; opening page 19 unnumbered, pp. 20..49 on top edge.
    pages: list[list[str]] = [
        [
            "Synthese (2022) 200:19-49",
            "Epistemic Reliability in Formal Models",
            "Abstract: We evaluate stability across empirical protocols.",
            "123",
        ]
    ]
    for folio in range(20, 50):
        pages.append(
            [
                f"{folio} A. Smith",
                f"Section text on printed journal page {folio}.",
                "123",
            ]
        )

    pdf_path = tmp_path / "springer-31p.pdf"
    pdf_path.write_bytes(make_standard_pdf(pages))
    opened = open_for_citation(pdf_path)

    expected = tuple(str(n) for n in range(19, 50))
    assert opened.printed_pages == expected
    assert "123" not in opened.printed_pages

    # p. 19 (backfilled unnumbered opening page) passes; fabricated p. 123 fails.
    assert (
        _run_citation_gates(
            "Opening definitions establish the analytical scope [@S1, p. 19].",
            printed_pages=opened.printed_pages,
        )
        == []
    )
    assert "citation-unprinted-page" in _run_citation_gates(
        "Logo number must never pass as a page [@S1, p. 123].",
        printed_pages=opened.printed_pages,
    )

    # Case B: '123' on bottom edge while true folios 20..24 sit at line index 2 (body line).
    body_folio_pages = [
        "Synthese (2022) 200:19-24\nTitle Line\nAbstract text.\n123",
        *[
            f"Synthese (2022) 200:19-24\nA. Smith\n{folio}\nBody line one.\nBody line two.\n123"
            for folio in range(20, 25)
        ],
    ]
    assert _printed_numbers(body_folio_pages, None) == ("19", "20", "21", "22", "23", "24")

    # Case C: unnumbered 4-page PDF with only constant '123' watermark returns empty tuple.
    watermark_only = [
        f"Unnumbered sheet {label}\nBody text.\n123" for label in ("A", "B", "C", "D")
    ]
    assert _printed_numbers(watermark_only, None) == ()

    # Negative guard: legitimate page '1' is preserved even if '1' appears in body lines on pages 2..5.
    legit_p1_pages = [
        "1\nOpening section text.\nSummary.",
        "2\nTable row\n1\nMore text.\nFooter note.",
        "3\nTable row\n1\nMore text.\nFooter note.",
        "4\nTable row\n1\nMore text.\nFooter note.",
        "5\nTable row\n1\nMore text.\nFooter note.",
    ]
    assert _printed_numbers(legit_p1_pages, None) == ("1", "2", "3", "4", "5")


# ---------------------------------------------------------------------------
# 2. Exact-total 'N of M' preference on MDPI embedded-figure lines
# ---------------------------------------------------------------------------


def test_mdpi_multi_n_of_m_prefers_exact_total_over_embedded_figure(tmp_path: Path) -> None:
    """MDPI line with both '6 of 20' and embedded '2 of 16' extracts '6' (matching total_pages=20)."""
    mixed_line = (
        "Sustainability 2021, 13, 2126 6 of 20 Sustainability 2020, 12, x FOR PEER REVIEW 2 of 16"
    )
    assert _extract_page_of(mixed_line, is_edge=True, total_pages=20, page_idx=5) == "6"
    assert _extract_page_of(mixed_line, is_edge=True, total_pages=20) == "6"

    # Reversed order on the same edge line also prefers exact-total M == 20.
    reversed_line = (
        "Sustainability 2020, 12, x FOR PEER REVIEW 2 of 16 Sustainability 2021, 13, 2126 6 of 20"
    )
    assert _extract_page_of(reversed_line, is_edge=True, total_pages=20, page_idx=5) == "6"

    # Full 20-page MDPI PDF with embedded figure footer on page 6.
    pages: list[list[str]] = []
    for idx in range(1, 21):
        if idx == 6:
            pages.append([mixed_line, "Figure 2 reproduces an earlier peer-review draft."])
        else:
            pages.append([f"Sustainability 2021, 13, 2126 {idx} of 20", f"Body on page {idx}."])
    pdf_path = tmp_path / "mdpi-20p.pdf"
    pdf_path.write_bytes(make_standard_pdf(pages))
    opened = open_for_citation(pdf_path)
    assert opened.printed_pages == tuple(str(n) for n in range(1, 21))

    # Separate-edge-line embedded figure ('6 of 20' on top edge, '2 of 16' on bottom edge).
    sep_pages = [
        (
            "Sustainability 2021, 13, 2126 6 of 20\nFigure 2 body.\n"
            "Sustainability 2020, 12, x FOR PEER REVIEW 2 of 16"
            if idx == 6
            else f"Sustainability 2021, 13, 2126 {idx} of 20\nBody on page {idx}."
        )
        for idx in range(1, 21)
    ]
    assert _printed_numbers(sep_pages, None) == tuple(str(n) for n in range(1, 21))

    # Adversarial negative: prose '6 of 20 participants and 2 of 16 controls' never extracts a folio.
    prose = "We surveyed 6 of 20 participants and 2 of 16 controls in the trial."
    assert _extract_page_of(prose, is_edge=True, total_pages=20, page_idx=5) is None


# ---------------------------------------------------------------------------
# 3. Publisher cover-sheet handling (JSTOR anti-fabrication & IOP recovery)
# ---------------------------------------------------------------------------


def test_jstor_cover_sheet_does_not_backfill_page_before_start(tmp_path: Path) -> None:
    """JSTOR cover stating pp. 263-292 before folio 263 must never fabricate folio '262'."""
    pages = [
        [
            "Economic History Review",
            "Source: The Economic History Review, Vol. 68, No. 1 (2015), pp. 263-292",
            "Published by: Wiley on behalf of the Economic History Society",
            "Stable URL: https://www.jstor.org/stable/43910001",
            "Your use of the JSTOR archive indicates your acceptance of the Terms & Conditions.",
        ],
        ["263", "Trade networks in early modern ports."],
        ["264", "Custom house ledgers recorded grain shipments."],
        ["265", "Regional price convergence accelerated after 1720."],
        ["266", "Conclusions on maritime integration."],
    ]
    pdf_path = tmp_path / "jstor-cover.pdf"
    pdf_path.write_bytes(make_standard_pdf(pages))
    opened = open_for_citation(pdf_path)

    assert opened.printed_pages == ("263", "264", "265", "266")
    assert "262" not in opened.printed_pages
    assert "citation-unprinted-page" in _run_citation_gates(
        "Fabricated pre-start folio must fail [@S1, p. 262].",
        printed_pages=opened.printed_pages,
    )
    assert (
        _run_citation_gates(
            "Opening journal page passes cleanly [@S1, p. 263].",
            printed_pages=opened.printed_pages,
        )
        == []
    )

    # Generic cover page (even without JSTOR brand) that explicitly states pp. 263-292 also blocks 262.
    generic_cover = [
        "Archive Cover Sheet\nSource: Journal of Policy, pp. 263-292\nArchived copy.",
        "263\nArticle opening page.",
        "264\nSecond article page.",
        "265\nThird article page.",
    ]
    assert _printed_numbers(generic_cover, None) == ("263", "264", "265")


def test_iop_cover_sheet_recovers_opening_page_1_and_year_2020(tmp_path: Path) -> None:
    """IOP download cover recovers year='2020' and backfills unnumbered article page '1' on page 1."""
    pages: list[list[str]] = [
        [
            "OPEN ACCESS",
            "Thermal Efficiency in Urban District Grids",
            "To cite this article: A. Smith et al 2020 J. Phys.: Conf. Ser. 1500 012001",
            "View the article online for updates and enhancements.",
            "Content from this work may be used under the terms of the Creative Commons Attribution 3.0 licence.",
            "This content was downloaded from IP address 192.0.2.1 on 14/05/2025 via iopscience.iop.org",
        ],
        [
            "Thermal Efficiency in Urban District Grids",
            "A. Smith and B. Patel",
            "Abstract",
            "District heating networks cut winter peak loads across northern cities.",
            "1. Introduction",
            "Unnumbered first article page text.",
        ],
    ]
    for folio in range(2, 11):
        pages.append([f"{folio}", f"Section content on article page {folio}."])

    pdf_path = tmp_path / "iop-article.pdf"
    pdf_path.write_bytes(make_standard_pdf(pages))
    opened = open_for_citation(pdf_path)

    assert opened.year == "2020"
    assert opened.printed_pages == tuple(str(n) for n in range(1, 11))
    assert (
        _run_citation_gates(
            "Opening article findings pass [@S1, p. 1] alongside conclusions [@S1, p. 10].",
            printed_pages=opened.printed_pages,
        )
        == []
    )

    # Cover sheet with no year falls back to article page 1 (page_texts[1]) for publication year.
    cover_no_year = [
        [
            "OPEN ACCESS",
            "View the article online for updates and enhancements.",
            "Content from this work may be used under the terms of the Creative Commons licence.",
            "Downloaded via iopscience.iop.org on 14 May 2025",
        ],
        [
            "Journal of Physics: Conference Series 1500 (2020) 012001",
            "Abstract",
            "First article page with publication metadata.",
        ],
        ["2", "Second article page."],
        ["3", "Third article page."],
    ]
    pdf_fallback = tmp_path / "iop-fallback-year.pdf"
    pdf_fallback.write_bytes(make_standard_pdf(cover_no_year))
    opened_fallback = open_for_citation(pdf_fallback)
    assert opened_fallback.year == "2020"
    assert opened_fallback.printed_pages == ("1", "2", "3")

    # Negative: To cite line with ONLY a download year must NOT return the download year.
    assert (
        publication_year(
            "To cite this article: A. Smith et al. Downloaded on 14 May 2025 from iopscience.iop.org"
        )
        is None
    )

    # Negative: non-cover page 0 without a year must NOT borrow a year from page 1.
    non_cover_no_year = [
        ["Untitled Working Draft", "Abstract", "No publication year appears on page one."],
        ["Copyright (c) 2021 Example Press", "2", "Second page text."],
    ]
    pdf_non_cover = tmp_path / "non-cover-no-year.pdf"
    pdf_non_cover.write_bytes(make_standard_pdf(non_cover_no_year))
    assert open_for_citation(pdf_non_cover).year is None


# ---------------------------------------------------------------------------
# 4. Squeezed Word-PDF 'Page2of 36' / 'Page3 of36' & 'Issue 3 116'
# ---------------------------------------------------------------------------


def test_squeezed_word_pdf_page_of_headers_and_redos_safety(tmp_path: Path) -> None:
    """Word-exported PDFs with 'Page2of 36' / 'Page3 of36' recover all 36/36 pages cleanly."""
    pages: list[list[str]] = []
    for n in range(1, 37):
        if n % 3 == 0:
            header = f"King's College London Policy Institute   Page{n} of36"
        elif n % 3 == 2:
            header = f"Page{n}of 36"
        else:
            header = f"Page {n} of 36"
        pages.append([header, f"Policy analysis text on page {n}."])

    pdf_path = tmp_path / "kcl-36p.pdf"
    pdf_path.write_bytes(make_standard_pdf(pages))
    opened = open_for_citation(pdf_path)

    assert opened.printed_pages == tuple(str(n) for n in range(1, 37))

    # Mismatched total_pages must NOT match squeezed Page2of 36.
    assert _extract_page_of("Page2of 36", is_edge=True, total_pages=12) is None
    assert _extract_page_of("Page3 of36", is_edge=True, total_pages=12) is None

    # Adversarial ReDoS check: long whitespace payload stays strictly linear-time.
    payload = "Page" + (" " * 50_000) + "2of 36"
    started = time.process_time()
    assert _extract_page_of(payload, is_edge=True, total_pages=36) is None
    assert (time.process_time() - started) < 0.5


def test_trailing_digit_running_header_recovers_final_page_116() -> None:
    """'BRICS LAW JOURNAL Volume IX (2022) Issue 3 116' recovers 116 when sequentially confirmed."""
    pages = [
        "112 BRICS LAW JOURNAL Volume IX (2022) Issue 3\nOpening legal analysis.",
        "A. IVANOV 113\nJurisdictional comparisons across member states.",
        "114 BRICS LAW JOURNAL Volume IX (2022) Issue 3\nArbitration enforcement mechanisms.",
        "A. IVANOV 115\nCross-border judicial cooperation.",
        "BRICS LAW JOURNAL Volume IX (2022) Issue 3 116\nConcluding remarks and references.",
    ]
    assert _printed_numbers(pages, None) == ("112", "113", "114", "115", "116")

    # Confirmed via N-2 gap when page N-1 has a glued/unextracted folio.
    gap_pages = [
        "114 BRICS LAW JOURNAL Volume IX (2022) Issue 3\nArbitration text.",
        "Unextracted folio page body.",
        "BRICS LAW JOURNAL Volume IX (2022) Issue 3 116\nFinal page text.",
    ]
    assert _printed_numbers(gap_pages, None) == ("114", "115", "116")

    # Adversarial negatives: unconfirmed trailing numbers after digits NEVER leak.
    assert (
        _printed_numbers(["BRICS LAW JOURNAL Volume IX (2022) Issue 3 116\nSingle page."], None)
        == ()
    )
    assert (
        _printed_numbers(
            [
                "Table 1 Summary Results 2022 50\nBody text one.",
                "Table 2 Regional Totals 2022 88\nBody text two.",
                "Region 10 20 30\nBody text three.",
            ],
            None,
        )
        == ()
    )


# ---------------------------------------------------------------------------
# 5. Bracketed edge folios '[2]'..'[13]' & unnumbered table-score rejection
# ---------------------------------------------------------------------------


def test_bracketed_edge_folios_and_table_score_rejection(tmp_path: Path) -> None:
    """Sequential '[2]'..'[13]' edge folios recover cleanly while isolated '[5]' and table rows fail."""
    # Positive A: unnumbered page 1 + '[2]'..'[13]' on edge lines recovers '1'..'13'.
    pages = [["Working Paper Series", "Title of Essay", "Abstract text."]]
    for folio in range(2, 14):
        pages.append([f"[{folio}]", f"Body analysis on page {folio}."])
    pdf_path = tmp_path / "bracketed-13p.pdf"
    pdf_path.write_bytes(make_standard_pdf(pages))
    opened = open_for_citation(pdf_path)
    assert opened.printed_pages == tuple(str(n) for n in range(1, 14))

    # Positive B: 4-page excerpt '[2]'..'[5]' recovers ('2', '3', '4', '5').
    excerpt = [f"[{n}]\nExcerpt body text on page {n}." for n in range(2, 6)]
    assert _printed_numbers(excerpt, None) == ("2", "3", "4", "5")

    # Negative A: isolated '[5]' citation on an edge line NEVER leaks as a folio.
    assert _printed_numbers(["Title\nBody text.\n[5]"], None) == ()
    assert _printed_numbers(["Page A text.\n[5]", "Page B text.\n[9]"], None) == ()

    # Negative B: unnumbered rubric/table score rows ('Middle 85', 'Lower 80', etc.) NEVER leak.
    rubric_pages = [
        "Assessment Rubric\nCriteria overview.\nMiddle 85\nLower 80",
        "Band Descriptors\nMarking guidance.\nMiddle 55\nLower 52",
        "Grade Boundaries\nModeration notes.\nMiddle\t68\nLower\t60",
        "Feedback Summary\nFinal comments.\nMiddle   45\nLower   40",
    ]
    assert _printed_numbers(rubric_pages, None) == ()

    # Positive C: sequential single-word running head ('Smith 14', 'Smith 15', 'Smith 16') still passes.
    running_author = [
        "Smith 14\nBody text on page 14.",
        "Smith 15\nBody text on page 15.",
        "Smith 16\nBody text on page 16.",
    ]
    assert _printed_numbers(running_author, None) == ("14", "15", "16")


# ---------------------------------------------------------------------------
# 6. Strictly punctuation-attached footnote superscript fallback
# ---------------------------------------------------------------------------


def test_punctuation_attached_footnote_superscript_positive_and_adversarial_negatives() -> None:
    """Punctuation-attached 1-3 digit footnotes pass fallback; decimals/stats/negations hard-block."""
    source_text = (
        "The historian challenges this “authoritative account.”12 On that basis the archive "
        "supports a revisionist interpretation.20 They further note a British-style "
        "“contrarian reading”.8 However, the clause,4 which preceded the treaty;7 raised "
        "a sharp question?3 Indeed, the survey found a mean of 3.14 metres (p < .05) across "
        "1,000 households at 10:30 local time, as documented on p.12 and pp.14 of vol.3 in "
        '2018. Retention reached 12% among 45 patients, and examiners said "12 students '
        'passed" while reviewers did not endorse the claim.19 They also described an '
        'under- standing of legal custom.11 Further notes reported:"50 patients" under '
        "Smith (2020):45 with sample N:50 at threshold alpha.05 across cohorts."
    )

    positive_quotes = [
        "challenges this “authoritative account.” On that basis",
        "supports a revisionist interpretation. They further note",
        "British-style “contrarian reading”. However, the clause, which preceded the treaty; raised a sharp question? Indeed",
        "described an understanding of legal custom.",
    ]
    for quote in positive_quotes:
        assert quote_appears_in_text(quote, source_text), quote
        blockers = _run_citation_gates(
            f'The paper states "{quote}" [@S1, p. 1].',
            printed_pages=("1",),
            source_text=source_text,
            single_unit=True,
        )
        assert "citation-quote-not-in-source" not in blockers, (quote, blockers)

    adversarial_quotes = [
        # Decimals must NEVER be stripped
        "found a mean of 3. metres across",
        "mean of 3.14 metres (p < .) across",
        # Thousands separators & times must NEVER be stripped
        "across 1, households at 10:30 local time",
        "households at 10: local time",
        # Abbreviations like p.12, pp.14, vol.3 must NEVER be stripped
        "as documented on p. and pp.14 of vol.3",
        "documented on p.12 and pp. of vol.3",
        "pp.14 of vol. in 2018",
        # Opening quote before digits must NEVER be stripped
        'examiners said " students passed"',
        'Further notes reported:" patients" under Smith',
        # Colon citations, single-letter ratios, and zero-leading values must NEVER be stripped
        "under Smith (2020): with sample N:50",
        "with sample N: at threshold alpha.05",
        "at threshold alpha. across cohorts",
        # Altered statistics must NEVER pass
        "Retention reached 15% among 45 patients",
        "Retention reached 12% among 40 patients",
        "documented on pp.14 of vol.3 in 2019",
        # Dropped negation must NEVER pass
        "reviewers did endorse the claim. They",
        # Writer inventing a footnote digit not in source must NEVER pass
        "challenges this “authoritative account.”99 On that basis",
    ]
    for bad_quote in adversarial_quotes:
        assert not quote_appears_in_text(bad_quote, source_text), bad_quote
        manuscript_line = (
            f"The paper claimed \u201c{bad_quote}\u201d [@S1, p. 1]."
            if '"' in bad_quote
            else f'The paper claimed "{bad_quote}" [@S1, p. 1].'
        )
        blockers = _run_citation_gates(
            manuscript_line,
            printed_pages=("1",),
            source_text=source_text,
            single_unit=True,
        )
        assert "citation-quote-not-in-source" in blockers, (bad_quote, blockers)

    # Cross-page quote combining edge-stripped running headers AND a footnote superscript passes.
    edge_text = (
        "The court rejected this “narrow interpretation.”14 On appeal the panel "
        "confirmed the broader statutory reading."
    )
    cross_quote = (
        "The court rejected this “narrow interpretation.” On appeal the panel "
        "confirmed the broader statutory reading."
    )
    assert (
        _run_citation_gates(
            f'The ruling held "{cross_quote}" [@S1, pp. 1-2].',
            printed_pages=("1", "2"),
            source_text="The court rejected this “narrow interpretation.”14\nHeader 2\nOn appeal the panel confirmed the broader statutory reading.",
            edge_stripped_text=edge_text,
            single_unit=True,
        )
        == []
    )

    # Adversarial ReDoS check: pathological repeated punctuation + digits stays linear-time.
    pathological = ("word.”123 " * 4000) + "tail"
    started = time.process_time()
    assert not quote_appears_in_text("completely absent fabricated quote", pathological)
    assert (time.process_time() - started) < 2.0
