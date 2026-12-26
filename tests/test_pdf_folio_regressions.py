"""Synthetic regression tests for PDF folio extraction and lowercase Roman page markers.

Covers four real-world publisher PDF folio issues without copyrighted/third-party files:
1. Merged wide-table ``Page N of M ...`` edge headers (>300 and >512 chars).
2. Institutional ``Page <N> ...`` and lowercase Roman front-matter ``Page <roman> ...`` headers.
3. Unnumbered opening-page backfill, single-page interior-gap backfill, and dominant-spine
   outlier filtering.
4. End-to-end lowercase Roman page markers across ``writer_markers``, ``manuscript_codec``,
   ``engine.gates``, ``citation_grounding.page_span_printed``, ``HarvardCtrPlugin``, and ``word.render``.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from helpers import docx_citation_fields, harvard_cite, make_standard_pdf

from essay_writer.citations import cite_open, pdf_visual
from essay_writer.citations.citation_grounding import page_span_printed
from essay_writer.citations.cite_open import (
    extract_printed_page_index_map_and_total,
    extract_printed_page_map,
    open_for_citation,
)
from essay_writer.citations.pdf_folio_extract import extract_page_of as _extract_page_of
from essay_writer.citations.pdf_folio_verify import printed_numbers as _printed_numbers
from essay_writer.citations.writer_markers import check_writer_text, parse_markers
from essay_writer.domain.ir import EvidenceCatalog, EvidenceRecord, ManuscriptIR
from essay_writer.domain.manuscript_codec import (
    extract_citation_anchors,
    parse_section_markdown,
)
from essay_writer.engine.gates import run_unified_gates
from essay_writer.word.render import render_word


def _make_manuscript(body_markdown: str) -> ManuscriptIR:
    section = parse_section_markdown(
        section_id="sec-1",
        heading="Analysis",
        body_markdown=body_markdown,
        heading_locked=False,
    )
    return ManuscriptIR(
        sequence_id="MOD1004AA-1",
        revision=1,
        contract_sha256="",
        evidence_sha256="",
        title="Synthetic Folio Verification Draft",
        sections=(section,),
    )


def _run_citation_gates(body_markdown: str, printed_pages: tuple[str, ...]) -> list[str]:
    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Synthetic Evaluation Report",
                authors=("Campbell, A.",),
                year="2024",
                locator="sources/report.pdf",
                printed_pages=printed_pages,
            ),
        )
    )
    report = run_unified_gates(_make_manuscript(body_markdown), evidence=evidence)
    return [f.code for f in report.blockers if f.gate_group == "citation"]


# ---------------------------------------------------------------------------
# 1. BMC-style unnumbered page 1 + merged wide-table Page N of M header
# ---------------------------------------------------------------------------


def test_bmc_unnumbered_opening_page_and_merged_wide_table_header(tmp_path: Path) -> None:
    """BMC-style Page 2..6 of 6 backfills '1' and extracts merged >300 / >512 char table headers."""
    wide_table_header_350 = (
        "Campbell et al. BMC Public Health (2022) 22:1778 Page 4 of 6 "
        "Table 3 Table of Associations between Housing Quality, Neighbourhood Access, "
        "Household Energy Burden, Indoor Thermal Comfort, Commuting Resilience, "
        "Preventive Care Attendance, and Self-Reported Wellbeing Scores Across All "
        "Regional Cohorts Included in the Longitudinal Panel Study"
    )
    assert len(wide_table_header_350) > 300

    wide_table_header_600 = wide_table_header_350 + (
        " with sensitivity adjustments for baseline household income, municipal transit "
        "density, seasonal temperature anomalies, tenancy duration, building insulation "
        "grade, local clinic capacity, and regional employment volatility across five "
        "consecutive survey waves"
    )
    assert len(wide_table_header_600) > 512

    for merged_header in (wide_table_header_350, wide_table_header_600):
        pages = [
            [
                "Campbell et al. BMC Public Health (2022) 22:1778",
                "RESEARCH ARTICLE",
                "Housing quality and community health outcomes",
                "Abstract",
                "Background: Longitudinal housing metrics predict clinical outcomes.",
            ],
            [
                "Campbell et al. BMC Public Health (2022) 22:1778 Page 2 of 6",
                "Methods and cohort recruitment across regional clinics.",
            ],
            [
                "Campbell et al. BMC Public Health (2022) 22:1778 Page 3 of 6",
                "Statistical modelling and sensitivity checks.",
            ],
            [
                merged_header,
                "Adjusted odds ratios remained stable across subgroups.",
            ],
            [
                "Campbell et al. BMC Public Health (2022) 22:1778 Page 5 of 6",
                "Discussion of policy implications for municipal housing standards.",
            ],
            [
                "Campbell et al. BMC Public Health (2022) 22:1778 Page 6 of 6",
                "Conclusions and funding acknowledgements.",
            ],
        ]
        pdf_path = tmp_path / f"bmc-{len(merged_header)}.pdf"
        pdf_path.write_bytes(make_standard_pdf(pages))
        opened = open_for_citation(pdf_path)

        assert opened.printed_pages == ("1", "2", "3", "4", "5", "6")
        blockers = _run_citation_gates(
            (
                "Opening cohort metrics highlight strong housing effects [@S1, p. 1]. "
                "Subgroup associations hold in the wide summary table [@S1, p. 4]."
            ),
            opened.printed_pages,
        )
        assert blockers == []

    # Merged header with wrong total_pages must NOT match
    assert (
        _extract_page_of(
            wide_table_header_600,
            is_edge=True,
            total_pages=12,
        )
        is None
    )


# ---------------------------------------------------------------------------
# 2. Copernicus-style high range + spurious body/edge 6, 2, 1
# ---------------------------------------------------------------------------


def test_copernicus_high_range_backfills_opening_page_and_filters_outliers(
    tmp_path: Path,
) -> None:
    """Copernicus 9071-9098 with 9072..9076 on pp. 2-6 backfills '9071' and drops stray 6, 2, 1."""
    pages = [
        [
            "Atmos. Chem. Phys., 23, 9071-9098, 2023",
            "Regional aerosol transport over coastal basins",
            "6",
            "2",
            "1",
            "Abstract: Boundary-layer mixing controls seasonal particulate levels.",
        ],
        ["9072", "Section 2: Field campaign instruments and calibration.", "6"],
        ["9073", "Section 3: Vertical profile measurements across stations.", "2"],
        ["9074", "Section 4: Chemical speciation and optical depth trends.", "1"],
        ["9075", "Section 5: Model comparison and uncertainty budget."],
        ["9076", "Section 6: Summary of coastal aerosol fluxes."],
    ]
    pdf_path = tmp_path / "copernicus.pdf"
    pdf_path.write_bytes(make_standard_pdf(pages))
    opened = open_for_citation(pdf_path)

    assert opened.printed_pages == ("9071", "9072", "9073", "9074", "9075", "9076")
    # Also confirm Unicode en-dash range header directly on extracted page texts
    endash_pages = [
        "\n".join(pages[0]).replace("9071-9098", "9071\u20139098"),
        *("\n".join(p) for p in pages[1:]),
    ]
    assert _printed_numbers(endash_pages, None) == (
        "9071",
        "9072",
        "9073",
        "9074",
        "9075",
        "9076",
    )
    assert "6" not in opened.printed_pages
    assert "2" not in opened.printed_pages
    assert "1" not in opened.printed_pages
    assert (
        _run_citation_gates(
            "Coastal aerosol fluxes vary seasonally [@S1, p. 9071].",
            opened.printed_pages,
        )
        == []
    )
    assert "citation-unprinted-page" in _run_citation_gates(
        "Unprinted stray folio should stay blocked [@S1, p. 6].",
        opened.printed_pages,
    )


# ---------------------------------------------------------------------------
# 3. ACL-style high range with glued interior folio and range-header end-page
# ---------------------------------------------------------------------------


def test_acl_interior_gap_backfill_and_range_header_end_page_filtered(
    tmp_path: Path,
) -> None:
    """ACL pages 8989-8994 backfills glued '8991' between 8990 and 8992 and drops stray 8994 on p. 1."""
    pages = [
        [
            "Proceedings of the 61st Annual Meeting of the ACL, pages 8989-8994",
            "Evaluating Reasoning Consistency in Retrieval Systems",
            "Abstract: We measure claim fidelity across multi-hop benchmarks.",
            "8989",
        ],
        ["2 Related Work", "Prior benchmarks evaluated single-hop accuracy.", "8990"],
        [
            "3 Error Analysis",
            "Long-context synthesis remains difficult for ma8991",
        ],
        ["4 Experimental Setup", "All models used deterministic decoding.", "8992"],
        ["5 Results", "Retrieval grounding reduced unsupported claims.", "8993"],
        ["6 Conclusion", "Structured citation checks improve reliability.", "8994"],
    ]
    pdf_path = tmp_path / "acl.pdf"
    pdf_path.write_bytes(make_standard_pdf(pages))
    opened = open_for_citation(pdf_path)

    assert opened.printed_pages == ("8989", "8990", "8991", "8992", "8993", "8994")
    # Ensure 8994 appears only once (from p. 6, not duplicated from p. 1 range header)
    assert opened.printed_pages.count("8994") == 1
    # Also confirm Unicode en-dash range header when p. 1 omits its standalone 8989 folio
    acl_endash_unnumbered_p1 = [
        "Proceedings of the 61st Annual Meeting of the ACL, pages 8989\u20138994\nTitle\nAbstract",
        *("\n".join(p) for p in pages[1:]),
    ]
    assert _printed_numbers(acl_endash_unnumbered_p1, None) == (
        "8989",
        "8990",
        "8991",
        "8992",
        "8993",
        "8994",
    )

    # Blank interior page between 8990 and 8992 must NEVER be backfilled (anti-fabrication)
    blank_gap_pages = [
        "Title\n8989",
        "Page two text\n8990",
        "",
        "Page four text\n8992",
    ]
    assert "8991" not in _printed_numbers(blank_gap_pages, None)


# ---------------------------------------------------------------------------
# 4. Scientific Reports-style dominant spine filtering table batch sizes 64, 128
# ---------------------------------------------------------------------------


def test_scientific_reports_spine_filters_table_batch_outliers(tmp_path: Path) -> None:
    """Dominant 1..6 folio spine drops spurious bottom-edge table batch sizes 64 and 128."""
    pages = [
        ["1", "Scientific Reports | Coastal flood forecasting", "Introduction text."],
        ["2", "Study area and tide-gauge network."],
        ["3", "Hydrodynamic model architecture."],
        ["4", "Validation across storm surge events."],
        [
            "5",
            "Table 2 Ablation of batch size on segmentation accuracy.",
            "64 IoU 0.812 F1 0.884 Recall 0.871",
            "128 IoU 0.819 F1 0.890 Recall 0.879",
        ],
        ["6", "Conclusion and open data availability."],
    ]
    pdf_path = tmp_path / "scirep.pdf"
    pdf_path.write_bytes(make_standard_pdf(pages))
    opened = open_for_citation(pdf_path)

    assert opened.printed_pages == ("1", "2", "3", "4", "5", "6")
    assert "64" not in opened.printed_pages
    assert "128" not in opened.printed_pages


# ---------------------------------------------------------------------------
# 5. GAO-style institutional headers + lowercase Roman front-matter end-to-end
# ---------------------------------------------------------------------------


def test_gao_institutional_roman_and_arabic_headers_end_to_end(tmp_path: Path) -> None:
    """GAO cover + Page i..iii + Page 1..3 extracts folios, passes gates/Harvard, blocks bad markers."""
    pages = [
        [
            "United States Government Accountability Office",
            "Report to Congressional Committees",
            "GAO-24-106185",
            "Environmental Cleanup",
            "May 2024",
        ],
        [
            "Page i GAO-24-106185 Environmental Cleanup",
            "Contents",
            "Letter and executive highlights.",
        ],
        [
            "Page ii GAO-24-106185 Environmental Cleanup",
            "Tables",
            "Summary of remediation schedules.",
        ],
        [
            "Page iii GAO-24-106185 Environmental Cleanup",
            "Abbreviations",
            "EPA Environmental Protection Agency.",
        ],
        [
            "Page 1 GAO-24-106185 Environmental Cleanup",
            "Background on legacy remediation sites.",
            "42",
        ],
        [
            "Page 2 GAO-24-106185 Environmental Cleanup",
            "Cost estimates and milestone tracking.",
            "100",
        ],
        [
            "Page 3 GAO-24-106185 Environmental Cleanup",
            "Recommendations for executive action.",
        ],
    ]
    pdf_path = tmp_path / "gao-report.pdf"
    pdf_path.write_bytes(make_standard_pdf(pages))
    opened = open_for_citation(pdf_path)

    assert opened.printed_pages == ("i", "ii", "iii", "1", "2", "3")

    # page_span_printed supports canonical lowercase Roman tokens and ranges
    assert page_span_printed("i", opened.printed_pages) is True
    assert page_span_printed("i-iii", opened.printed_pages) is True
    assert page_span_printed("i\u2013iii", opened.printed_pages) is True
    assert page_span_printed("ix", opened.printed_pages) is False
    assert page_span_printed("iiiv", opened.printed_pages) is False
    assert page_span_printed("iii-i", opened.printed_pages) is False
    assert page_span_printed("i-3", opened.printed_pages) is False

    # Valid Roman single, Roman range (hyphen and en-dash), and Arabic pass unified gates
    valid_text = (
        "Front-matter contents outline the audit scope [@S1, p. i]. "
        "Prefatory tables and abbreviations span three pages [@S1, pp. i-iii]. "
        "En-dash front-matter ranges also pass cleanly [@S1, pp. i\u2013iii]. "
        "Recommendations appear on the third numbered body page [@S1, p. 3]."
    )
    assert _run_citation_gates(valid_text, opened.printed_pages) == []

    # Anchors and markers parse cleanly for valid Roman locators (including iv–vi)
    scan_ok = parse_markers("Check [@S1, p. i], [@S1, pp. i-iii], and [@S1, pp. iv\u2013vi].")
    assert scan_ok.broken == ()
    assert [span.items[0].page for span in scan_ok.spans] == ["i", "i-iii", "iv\u2013vi"]
    anchors_ok = extract_citation_anchors(
        "Check [@S1, p. i], [@S1, pp. i-iii], and [@S1, pp. iv\u2013vi]."
    )
    assert [a.page for a in anchors_ok] == ["i", "i-iii", "iv\u2013vi"]

    # Unprinted Roman page ix -> citation-unprinted-page
    unprinted_blockers = _run_citation_gates(
        "Fabricated front-matter page must fail [@S1, p. ix].",
        opened.printed_pages,
    )
    assert "citation-unprinted-page" in unprinted_blockers
    assert "citation-broken-marker" not in unprinted_blockers

    # Partially unprinted Roman range ii-iv (iv missing) -> citation-unprinted-page
    partial_blockers = _run_citation_gates(
        "Range extending past printed front matter must fail [@S1, pp. ii-iv].",
        opened.printed_pages,
    )
    assert "citation-unprinted-page" in partial_blockers

    # Wide Roman range (>50 span) still verifies interior pages instead of endpoints only
    wide_roman_blockers = _run_citation_gates(
        "Unprinted interior Roman folios must fail [@S1, pp. i-lii].",
        ("i", "lii"),
    )
    assert "citation-unprinted-page" in wide_roman_blockers

    # Malformed markers -> citation-broken-marker
    for bad_marker in (
        "[@S1, p. abc]",
        "[@S1, p. iiiv]",
        "[@S1, p. in]",
        "[@S1, p. id]",
        "[@S1, p. mix]",
        "[@S1, p. civil]",
        "[@S1, p. did]",
        "[@S1, pp. iii-i]",
        "[@S1, pp. i-3]",
        "[@S1, pp. i]",
        "[@S1, p. i-iii]",
        "[@S1, p. I]",
    ):
        scan_bad = parse_markers(f"Bad cite {bad_marker}.")
        assert scan_bad.broken, f"Expected broken marker for {bad_marker}"
        bad_blockers = _run_citation_gates(f"Bad cite {bad_marker}.", opened.printed_pages)
        assert "citation-broken-marker" in bad_blockers, (bad_marker, bad_blockers)

    # Raw author-year with Roman page is still refused by writer_markers
    raw_issue = check_writer_text("According to (GAO, 2024, p. i) the cleanup stalled.", [])
    assert raw_issue is not None
    assert raw_issue.code == "author-year"

    # HarvardCtrPlugin & Word rendering produce clean Harvard Roman in-text citations
    source = {
        "source_id": "src-gao",
        "short_id": "S1",
        "author": "Government Accountability Office",
        "organisation": True,
        "year": "2024",
        "title": "Environmental Cleanup",
        "place": "Washington, DC",
        "publisher": "GAO",
    }
    assert harvard_cite([source], parse_markers("[@S1, p. i]").spans[0]) == (
        "(Government Accountability Office, 2024, p. i)"
    )
    assert harvard_cite([source], parse_markers("[@S1, pp. i-iii]").spans[0]) == (
        "(Government Accountability Office, 2024, pp. i\u2013iii)"
    )

    docx_bytes = render_word(
        {
            "title": "Cleanup Review",
            "sections": [
                {
                    "heading": "Overview",
                    "paragraphs": [
                        "Scope summary [@S1, p. i] and front matter [@S1, pp. i-iii].",
                    ],
                }
            ],
        },
        sources=[source],
        requirements={"title": "Cleanup Review"},
    )
    docx_path = tmp_path / "roman-render.docx"
    docx_path.write_bytes(docx_bytes)
    fields = docx_citation_fields(docx_path)
    visible = [field["visible"] for field in fields]
    assert "(Government Accountability Office, 2024, p. i)" in visible
    assert "(Government Accountability Office, 2024, pp. i\u2013iii)" in visible


# ---------------------------------------------------------------------------
# 6. Prose sentence & non-Roman negative guards + ReDoS safety
# ---------------------------------------------------------------------------


def test_prose_sentence_and_non_roman_headers_never_invent_folios() -> None:
    """Prose 'Page 3 shows...' and non-Roman words after 'Page ' never invent folios."""
    single_prose = ["Page 3 shows that the effect doubled.\nAdditional analysis follows."]
    assert _printed_numbers(single_prose, None) == ()

    non_roman_headers = [
        "Page in GAO-24-106185 Environmental Cleanup\nBody text.",
        "Page id GAO-24-106185 Environmental Cleanup\nBody text.",
        "Page mix GAO-24-106185 Environmental Cleanup\nBody text.",
        "Page civil GAO-24-106185 Environmental Cleanup\nBody text.",
        "Page did GAO-24-106185 Environmental Cleanup\nBody text.",
        "Page iiiv GAO-24-106185 Environmental Cleanup\nBody text.",
    ]
    assert _printed_numbers(non_roman_headers, None) == ()

    # Adversarial long line ReDoS check on _extract_page_of and _printed_numbers
    payload = "Campbell et al. " + (" " * 50_000) + "Page 2 of 4 Table 3"
    t0 = time.process_time()
    assert _extract_page_of(payload, is_edge=True, total_pages=4) is None
    assert _printed_numbers([payload, payload], None) == ()
    assert time.process_time() - t0 < 0.5


def test_bare_lowercase_roman_front_matter_sequence_and_stray_negative(tmp_path: Path) -> None:
    romans = (
        "i",
        "ii",
        "iii",
        "iv",
        "v",
        "vi",
        "vii",
        "viii",
        "ix",
        "x",
        "xi",
        "xii",
        "xiii",
        "xiv",
    )
    pages = [[f"Front matter text for {r}.", r] for r in romans] + [
        ["Body chapter one.", "1"],
        ["Body chapter two.", "2"],
        ["Body chapter three.", "3"],
    ]
    pdf_path = tmp_path / "roman_front.pdf"
    pdf_path.write_bytes(make_standard_pdf(pages))
    opened = open_for_citation(pdf_path, write_cache=False)
    expected = (*romans, "1", "2", "3")
    assert opened.printed_pages == expected
    assert page_span_printed("i-xiv", opened.printed_pages) is True
    pmap = extract_printed_page_map(pdf_path)
    assert set(expected).issubset(pmap.keys())

    # Negative control: stray isolated 'i' or 'v' without a sequential Roman run is rejected.
    assert _printed_numbers(["Some lone preface text.\ni\n"], None) == ()
    assert _printed_numbers(["Body page text.\nv\n", "Next page text.\n1\n"], None) == ("1",)

    # Sparse Roman pages whose edge-stripped body would otherwise be empty stay in extract_printed_page_map.
    sparse_pages = [["Series Header", r] for r in ("i", "ii", "iii")] + [
        ["Series Header", "Body page one.", "1"],
        ["Series Header", "Body page two.", "2"],
    ]
    sparse_pdf = tmp_path / "sparse_roman.pdf"
    sparse_pdf.write_bytes(make_standard_pdf(sparse_pages))
    sparse_opened = open_for_citation(sparse_pdf, write_cache=False)
    sparse_map = extract_printed_page_map(sparse_pdf)
    assert sparse_opened.printed_pages == ("i", "ii", "iii", "1", "2")
    assert set(sparse_opened.printed_pages) == set(sparse_map.keys())


def test_extract_acm_edge_folio_allows_download_in_title_and_rejects_banners() -> None:
    from essay_writer.citations.pdf_folio_extract import extract_acm_edge_folio

    assert (
        extract_acm_edge_folio(
            "Streaming and Download Behaviour in Mobile Networks    14:5",
            total_pages=20,
        )
        == "5"
    )
    assert (
        extract_acm_edge_folio(
            "Downloading Large Datasets Efficiently   14:5",
            total_pages=20,
        )
        == "5"
    )
    assert (
        extract_acm_edge_folio(
            "User Downloads and Cache Design   14:5",
            total_pages=20,
        )
        == "5"
    )

    for banner in (
        "Downloaded from https://dl.acm.org on 2025-01-10   14:5",
        "Last accessed 12 May 2025   14:5",
        "Downloaded by Guest on 2025-01-10   14:5",
        "Retrieved from https://example.org/paper   14:5",
        "Article accessed on 12 May 2025   14:5",
        "Terms of Access   14:5",
        "DOI: 10.1145/1234567   14:5",
        "This content was downloaded from JSTOR   14:5",
        "Article downloaded: 14:5",
        "PDF downloaded 2024-05-01 14:5",
        "Retrieved 2024-05-01 14:5",
        "Archive retrieved: 2024-05-01 14:5",
    ):
        assert extract_acm_edge_folio(banner, total_pages=20) is None, banner


def test_load_confined_printed_pages_and_caller_security_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pages = [
        ["Quarterly Review", "10", "First body paragraph on housing supply."],
        ["Quarterly Review", "11", "Second body paragraph on transit demand."],
        ["Quarterly Review", "12", "Third body paragraph on zoning reform."],
    ]
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    pdf_path = real_dir / "paper.pdf"
    pdf_path.write_bytes(make_standard_pdf(pages))

    loaded = cite_open.load_confined_printed_pages(
        pdf_path,
        require_file=True,
        check_symlink_chain=True,
    )
    assert loaded is not None
    target, page_texts, by_page, cleaned_pages = loaded
    assert target == pdf_path
    assert len(page_texts) == 3
    assert by_page == (("10",), ("11",), ("12",))
    assert "First body paragraph on housing supply." in cleaned_pages[0]
    assert "Quarterly Review" not in cleaned_pages[0]

    assert set(extract_printed_page_map(pdf_path)) == {"10", "11", "12"}
    idx_map, total = extract_printed_page_index_map_and_total(pdf_path)
    assert set(idx_map) == {"10", "11", "12"}
    assert total == 3
    assert set(pdf_visual.extract_printed_page_visual_metrics(pdf_path)) == {"10", "11", "12"}

    symlink_pdf = real_dir / "link.pdf"
    symlink_pdf.symlink_to(pdf_path)
    assert cite_open.load_confined_printed_pages(symlink_pdf) is None
    assert extract_printed_page_map(symlink_pdf) == {}
    assert extract_printed_page_index_map_and_total(symlink_pdf) == ({}, 0)
    assert pdf_visual.extract_printed_page_visual_metrics(symlink_pdf) == {}

    txt_path = real_dir / "notes.txt"
    txt_path.write_text("10\nNot a PDF", encoding="utf-8")
    assert cite_open.load_confined_printed_pages(txt_path) is None
    assert extract_printed_page_map(txt_path) == {}
    assert extract_printed_page_index_map_and_total(txt_path) == ({}, 0)
    assert pdf_visual.extract_printed_page_visual_metrics(txt_path) == {}

    fake_pdf_dir = real_dir / "folder.pdf"
    fake_pdf_dir.mkdir()
    load_calls: list[Path] = []
    real_load = cite_open.load_pdf_pages

    def _recording_load(
        path: Path,
        essay_id: str | None = None,
        *,
        write_cache: bool = False,
        record_gaps: bool = False,
    ) -> object:
        load_calls.append(path)
        return real_load(path, essay_id, write_cache=write_cache, record_gaps=record_gaps)

    monkeypatch.setattr(cite_open, "load_pdf_pages", _recording_load)
    assert cite_open.load_confined_printed_pages(fake_pdf_dir, require_file=True) is None
    assert extract_printed_page_index_map_and_total(fake_pdf_dir) == ({}, 0)
    assert pdf_visual.extract_printed_page_visual_metrics(fake_pdf_dir) == {}
    assert load_calls == []
    assert extract_printed_page_map(fake_pdf_dir) == {}
    assert load_calls == []

    linked_parent = tmp_path / "linked-parent"
    linked_parent.symlink_to(real_dir)
    chained_pdf = linked_parent / "paper.pdf"
    assert (
        cite_open.load_confined_printed_pages(
            chained_pdf,
            require_file=True,
            check_symlink_chain=True,
        )
        is None
    )
    assert extract_printed_page_index_map_and_total(chained_pdf) == ({}, 0)

    monkeypatch.chdir(tmp_path)
    rel_chained_pdf = Path("linked-parent/paper.pdf")
    assert (
        cite_open.load_confined_printed_pages(
            rel_chained_pdf,
            require_file=True,
            check_symlink_chain=True,
        )
        is None
    )
    assert extract_printed_page_index_map_and_total(rel_chained_pdf) == ({}, 0)

    with monkeypatch.context() as mp:
        mp.chdir(real_dir)
        mp.setattr(Path, "cwd", staticmethod(lambda: linked_parent))
        assert (
            cite_open.load_confined_printed_pages(
                Path("paper.pdf"),
                require_file=True,
                check_symlink_chain=True,
            )
            is None
        )
        assert extract_printed_page_index_map_and_total(Path("paper.pdf")) == ({}, 0)

    with monkeypatch.context() as mp:
        mp.chdir(real_dir)
        mp.setattr(cite_open, "workspace_root", lambda: linked_parent)
        mp.setattr(cite_open, "research_file", lambda _eid, _raw: pdf_path)
        assert (
            cite_open.load_confined_printed_pages(
                Path("paper.pdf"),
                essay_id="MOD1-1",
                require_file=True,
                check_symlink_chain=True,
            )
            is None
        )
        assert extract_printed_page_index_map_and_total(Path("paper.pdf"), essay_id="MOD1-1") == (
            {},
            0,
        )

    monkeypatch.setattr(cite_open, "load_pdf_pages", real_load)
    for bad_allowed in (None, symlink_pdf, txt_path, fake_pdf_dir, chained_pdf):
        monkeypatch.setattr(cite_open, "research_file", lambda _eid, _raw, p=bad_allowed: p)
        assert cite_open.load_confined_printed_pages(pdf_path, essay_id="MOD1-1") is None
        assert extract_printed_page_map(pdf_path, essay_id="MOD1-1") == {}
        assert (
            cite_open.load_confined_printed_pages(
                pdf_path,
                essay_id="MOD1-1",
                require_file=True,
                check_symlink_chain=True,
            )
            is None
        )
        assert extract_printed_page_index_map_and_total(pdf_path, essay_id="MOD1-1") == ({}, 0)
        assert pdf_visual.extract_printed_page_visual_metrics(pdf_path, essay_id="MOD1-1") == {}

    from essay_writer.citations import pdf_slice

    with monkeypatch.context() as mp:
        mp.setattr(pdf_slice, "research_file", lambda _eid, _raw: chained_pdf)
        assert pdf_slice.read_confined_pdf_bytes(pdf_path, essay_id="MOD1-1") is None
    with monkeypatch.context() as mp:
        mp.chdir(real_dir)
        mp.setattr(pdf_slice, "workspace_root", lambda: linked_parent)
        mp.setattr(pdf_slice, "research_file", lambda _eid, _raw: pdf_path)
        assert pdf_slice.read_confined_pdf_bytes(Path("paper.pdf"), essay_id="MOD1-1") is None

    monkeypatch.setattr(cite_open, "research_file", lambda _eid, _raw: pdf_path)

    from types import SimpleNamespace

    monkeypatch.setattr(
        cite_open,
        "load_pdf_pages",
        lambda *_a, **_kw: SimpleNamespace(page_texts=[]),
    )
    assert cite_open.load_confined_printed_pages(pdf_path, essay_id="MOD1-1") is None
    assert extract_printed_page_map(pdf_path, essay_id="MOD1-1") == {}
    assert extract_printed_page_index_map_and_total(pdf_path, essay_id="MOD1-1") == ({}, 0)
    assert pdf_visual.extract_printed_page_visual_metrics(pdf_path, essay_id="MOD1-1") == {}

    monkeypatch.setattr(
        cite_open,
        "load_pdf_pages",
        lambda *_a, **_kw: SimpleNamespace(page_texts=["   ", ""]),
    )
    assert extract_printed_page_index_map_and_total(pdf_path, essay_id="MOD1-1") == ({}, 0)

    def _raise_oserror(*_a: object, **_kw: object) -> object:
        raise OSError("unreadable")

    monkeypatch.setattr(cite_open, "load_pdf_pages", _raise_oserror)
    assert cite_open.load_confined_printed_pages(pdf_path, essay_id="MOD1-1") is None
    assert extract_printed_page_map(pdf_path, essay_id="MOD1-1") == {}
    assert extract_printed_page_index_map_and_total(pdf_path, essay_id="MOD1-1") == ({}, 0)
    assert pdf_visual.extract_printed_page_visual_metrics(pdf_path, essay_id="MOD1-1") == {}

    monkeypatch.setattr(cite_open, "load_pdf_pages", real_load)
    visual_target: list[Path] = []
    real_read_bytes = pdf_visual.read_confined_pdf_bytes

    def _spy_read_bytes(p: Path, *, essay_id: str | None = None) -> bytes | None:
        visual_target.append(p)
        return real_read_bytes(p, essay_id=essay_id)

    monkeypatch.setattr(pdf_visual, "read_confined_pdf_bytes", _spy_read_bytes)
    alt_pdf = real_dir / "alt.pdf"
    alt_pdf.write_bytes(make_standard_pdf(pages))
    monkeypatch.setattr(cite_open, "research_file", lambda _eid, _raw: alt_pdf)
    assert set(pdf_visual.extract_printed_page_visual_metrics(pdf_path, essay_id="MOD1-1")) == {
        "10",
        "11",
        "12",
    }
    assert visual_target == [alt_pdf]


def test_pdf_io_single_fd_reader_and_opened_paper_single_pass_projections(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import hashlib
    import os
    import sys

    from essay_writer.citations import pdf_io

    pages = [
        ["Quarterly Review", "10", "First body paragraph on housing supply."],
        ["Quarterly Review", "11", "Second body paragraph on transit demand."],
        ["Quarterly Review", "12", "Third body paragraph on zoning reform."],
    ]
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    pdf_bytes = make_standard_pdf(pages)
    pdf_path = real_dir / "paper.pdf"
    pdf_path.write_bytes(pdf_bytes)
    expected_sha = hashlib.sha256(pdf_bytes).hexdigest()

    # 1) pdf_io.read_regular_pdf happy paths (full bytes+sha, metadata-only)
    full = pdf_io.read_regular_pdf(
        pdf_path,
        require_nonempty=True,
        require_pdf_magic=True,
        compute_sha256=True,
        return_bytes=True,
    )
    assert full.data == pdf_bytes
    assert full.sha256 == expected_sha
    assert full.is_pdf is True
    assert full.stat_result.st_size == len(pdf_bytes)

    meta_only = pdf_io.read_regular_pdf(
        pdf_path,
        require_nonempty=True,
        require_pdf_magic=True,
        compute_sha256=False,
        return_bytes=False,
    )
    assert meta_only.data is None
    assert meta_only.sha256 is None
    assert meta_only.is_pdf is True

    # 2) pdf_io refusals: symlink, NTFS junction, directory, FIFO, samestat TOCTOU, bad magic, size cap
    sym_pdf = real_dir / "sym.pdf"
    sym_pdf.symlink_to(pdf_path)
    assert pdf_io.confine_pdf_path(sym_pdf) is None
    with pytest.raises(OSError, match="symlink"):
        pdf_io.read_regular_pdf(sym_pdf)

    dir_pdf = real_dir / "dir.pdf"
    dir_pdf.mkdir()
    assert pdf_io.confine_pdf_path(dir_pdf, require_file=True) is None
    with pytest.raises(OSError, match="regular file"):
        pdf_io.read_regular_pdf(dir_pdf)

    bad_magic_pdf = real_dir / "bad.pdf"
    bad_magic_pdf.write_bytes(b"NOT A PDF AT ALL")
    with pytest.raises(OSError, match="valid PDF"):
        pdf_io.read_regular_pdf(bad_magic_pdf, require_nonempty=True, require_pdf_magic=True)
    bad_magic_ok = pdf_io.read_regular_pdf(
        bad_magic_pdf, require_nonempty=True, require_pdf_magic=False, compute_sha256=True
    )
    assert bad_magic_ok.is_pdf is False
    assert bad_magic_ok.sha256 == hashlib.sha256(b"NOT A PDF AT ALL").hexdigest()

    with pytest.raises(OSError, match="exceeds the maximum readable PDF size"):
        pdf_io.read_regular_pdf(pdf_path, max_bytes=16)

    with monkeypatch.context() as mp:
        mp.setattr(os.path, "samestat", lambda _a, _b: False)
        with pytest.raises(OSError, match="symlink"):
            pdf_io.read_regular_pdf(pdf_path)

    real_is_junction = getattr(Path, "is_junction", None)
    j_norm = os.path.normcase(os.path.normpath(str(pdf_path)))

    def _fake_is_junction(self: Path) -> bool:
        if os.path.normcase(os.path.normpath(str(self))) == j_norm:
            return True
        return bool(real_is_junction(self)) if callable(real_is_junction) else False

    with monkeypatch.context() as mp:
        mp.setattr(Path, "is_junction", _fake_is_junction, raising=False)
        assert pdf_io.confine_pdf_path(pdf_path) is None
        with pytest.raises(OSError, match="symlink"):
            pdf_io.read_regular_pdf(pdf_path)

    if sys.platform != "win32" and hasattr(os, "mkfifo"):
        fifo_pdf = real_dir / "fifo.pdf"
        os.mkfifo(fifo_pdf)
        with pytest.raises(OSError, match="regular file"):
            pdf_io.read_regular_pdf(fifo_pdf)

    # 3) OpenedPaper exposes single-pass total_pages, page_index_map, and cleaned_page_map
    load_calls: list[Path] = []
    real_load = cite_open.load_pdf_pages

    def _counting_load(
        target: Path,
        essay_id: str | None,
        *,
        write_cache: bool,
        record_gaps: bool = True,
    ) -> object:
        load_calls.append(Path(target))
        return real_load(target, essay_id, write_cache=write_cache, record_gaps=record_gaps)

    monkeypatch.setattr(cite_open, "load_pdf_pages", _counting_load)
    opened = open_for_citation(pdf_path, write_cache=False)
    assert len(load_calls) == 1
    assert opened.total_pages == 3
    assert set(opened.page_index_map) == {"10", "11", "12"}
    assert opened.page_index_map["10"][0] == 0
    assert opened.page_index_map["12"][0] == 2
    assert set(opened.cleaned_page_map) == {"10", "11", "12"}
    assert "First body paragraph on housing supply." in opened.cleaned_page_map["10"]
    assert "Quarterly Review" not in opened.cleaned_page_map["10"]

    monkeypatch.setattr(cite_open, "load_pdf_pages", real_load)
    assert dict(opened.page_index_map) == extract_printed_page_index_map_and_total(pdf_path)[0]
    assert dict(opened.cleaned_page_map) == extract_printed_page_map(pdf_path)


def test_unicode_author_initials_in_running_headers_extract_folios_linear_time() -> None:
    from essay_writer.citations.pdf_folio_extract import (
        edge_folio_tokens,
        extract_raw_page_folios,
    )
    from essay_writer.citations.pdf_folio_verify import printed_numbers_by_page

    pages = [
        "Title page\nSarul, M., Bal Koçyiğit, F., & Yılmaz, Ç.\nAbstract text.",
        *[f"Sarul, M., Bal Koçyiğit, F., & Yılmaz, Ç. {num}\nBody text." for num in range(60, 75)],
    ]
    assert len(pages) == 16

    for idx, num in enumerate(range(60, 75), start=1):
        raw = extract_raw_page_folios(pages[idx], page_idx=idx, total_pages=len(pages))
        assert str(num) in raw.edge_hits

    by_page = printed_numbers_by_page(pages, None)
    assert [tokens[0] for tokens in by_page[1:]] == [str(num) for num in range(60, 75)]

    assert edge_folio_tokens("60 Ç. Yılmaz") == ["60"]
    assert edge_folio_tokens("61 Öztürk, A.") == ["61"]
    assert edge_folio_tokens("Müller, Ü. 62") == ["62"]
    assert edge_folio_tokens("Nowak, Ł. 63") == ["63"]
    assert edge_folio_tokens("René, É. 64") == ["64"]
    assert edge_folio_tokens("60 et al.") == []

    adversarial_lines = [
        ("a" * 50_000) + " 60",
        ("Ç." * 25_000) + " 60",
        ("a.b-" * 12_500) + " 60",
    ]
    for line in adversarial_lines:
        t0 = time.process_time()
        assert edge_folio_tokens(line) == []
        assert time.process_time() - t0 < 2.0
