"""Paired positive and adversarial regression tests for Harvard generational suffixes,
strictly scoped space-after-hyphen PDF wrap matching, and cross-page running header stripping.
"""

from __future__ import annotations

import time
from pathlib import Path

from helpers import make_standard_pdf

from essay_writer.citations.cite_open import open_for_citation, strip_repeated_edge_headers
from essay_writer.citations.harvard import (
    HarvardCatalog,
    cite_name,
    format_reference,
    sort_name,
)
from essay_writer.citations.harvard._authors import format_harvard_author, parse_authors
from essay_writer.citations.harvard._style import load_style
from essay_writer.domain.ir import EvidenceCatalog, EvidenceRecord, ManuscriptIR
from essay_writer.domain.manuscript_codec import (
    parse_section_markdown,
    quote_appears_in_text,
)
from essay_writer.engine.evidence_verify import (
    load_verified_source_texts,
    verify_and_open_evidence,
)
from essay_writer.engine.gates import run_unified_gates
from essay_writer.research.sources import (
    short_form,
    split_natural_person,
    structured_authors,
    surname,
)

_STYLE = load_style()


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
        title="Quote and Citation Verification Draft",
        sections=(section,),
    )


def _source(author: str, *, year: str = "2024", title: str = "Empirical study") -> dict[str, str]:
    return {
        "source_id": "s1",
        "author": author,
        "year": year,
        "title": title,
    }


# ---------------------------------------------------------------------------
# 1. Harvard generational author suffixes
# ---------------------------------------------------------------------------


def test_harvard_generational_suffixes_natural_and_inverted() -> None:
    """Natural and inverted suffixed personal names format consistently and cite surname only."""
    cases = [
        ("John Smith Jr.", "Smith", "Smith, J., Jr.", "(Smith, 2024)", "Smith"),
        ("John Smith Jr", "Smith", "Smith, J., Jr", "(Smith, 2024)", "Smith"),
        ("Martin Luther King Jr.", "King", "King, M.L., Jr.", "(King, 2024)", "King"),
        ("John Smith III", "Smith", "Smith, J., III", "(Smith, 2024)", "Smith"),
        ("Jane Doe Sr.", "Doe", "Doe, J., Sr.", "(Doe, 2024)", "Doe"),
        ("Jane Doe Sr", "Doe", "Doe, J., Sr", "(Doe, 2024)", "Doe"),
        ("Robert Miller II", "Miller", "Miller, R., II", "(Miller, 2024)", "Miller"),
        ("Robert Miller IV", "Miller", "Miller, R., IV", "(Miller, 2024)", "Miller"),
        ("Smith, J., Jr.", "Smith", "Smith, J., Jr.", "(Smith, 2024)", "Smith"),
        ("Smith, John, Jr.", "Smith", "Smith, J., Jr.", "(Smith, 2024)", "Smith"),
        ("Smith, J. Jr.", "Smith", "Smith, J., Jr.", "(Smith, 2024)", "Smith"),
        ("Smith, J., III", "Smith", "Smith, J., III", "(Smith, 2024)", "Smith"),
        ("SMITH, J., Jr.", "Smith", "Smith, J., Jr.", "(Smith, 2024)", "Smith"),
        ("John SMITH Jr.", "Smith", "Smith, J., Jr.", "(Smith, 2024)", "Smith"),
        (
            "Johannes van der Berg Jr.",
            "van der Berg",
            "van der Berg, J., Jr.",
            "(van der Berg, 2024)",
            "van der Berg",
        ),
        ("Patrick O'Connor Jr.", "O'Connor", "O'Connor, P., Jr.", "(O'Connor, 2024)", "O'Connor"),
    ]
    for raw_author, expected_cite, expected_ref_author, expected_in_text, expected_sort in cases:
        src = _source(raw_author)
        cat = HarvardCatalog.from_sources([src])

        assert cite_name(src, _STYLE) == expected_cite, raw_author
        assert cat.cite([{"source_id": "s1"}]) == expected_in_text, raw_author
        assert short_form(src) == expected_in_text, raw_author
        assert format_harvard_author(raw_author) == expected_ref_author, raw_author
        assert format_reference(src).text == f"{expected_ref_author} (2024) Empirical study.", (
            raw_author
        )
        assert sort_name(src) == expected_sort, raw_author
        # Formatting must stay idempotent on already-formatted strings.
        assert format_harvard_author(expected_ref_author) == expected_ref_author, raw_author

    assert surname("John Smith Jr.") == "Smith"
    assert surname("John Smith III") == "Smith"
    assert surname("Smith, J., Jr.") == "Smith"
    assert split_natural_person("John Smith Jr.") == ("Smith", "John")
    assert split_natural_person("Martin Luther King Jr.") == ("King", "Martin Luther")
    assert split_natural_person("John Smith III") == ("Smith", "John")
    # Two-word "Smith Jr." has no given name and must never treat "Jr." as a surname.
    assert split_natural_person("Smith Jr.") is None


def test_harvard_generational_suffixes_multi_author_and_structured() -> None:
    """Multi-author lists with suffixed authors never split Jr./III into a separate author."""
    multi_cases = [
        (
            "John Smith Jr. and Jane Doe",
            "Smith and Doe",
            "(Smith and Doe, 2024)",
            "Smith, J., Jr. and Doe, J.",
            "Smith",
        ),
        (
            "Smith, J., Jr. and Doe, J.",
            "Smith and Doe",
            "(Smith and Doe, 2024)",
            "Smith, J., Jr. and Doe, J.",
            "Smith",
        ),
        (
            "Smith, J., Jr. and Jane Doe",
            "Smith and Doe",
            "(Smith and Doe, 2024)",
            "Smith, J., Jr. and Doe, J.",
            "Smith",
        ),
        (
            "Smith, J., Jr.; Doe, J.",
            "Smith and Doe",
            "(Smith and Doe, 2024)",
            "Smith, J., Jr. and Doe, J.",
            "Smith",
        ),
        (
            "Smith, J., Jr., Brown, A. and Doe, J.",
            "Smith, Brown and Doe",
            "(Smith, Brown and Doe, 2024)",
            "Smith, J., Jr., Brown, A. and Doe, J.",
            "Smith",
        ),
        (
            "John Smith Jr., Alice Brown and Jane Doe",
            "Smith, Brown and Doe",
            "(Smith, Brown and Doe, 2024)",
            "Smith, J., Jr., Brown, A. and Doe, J.",
            "Smith",
        ),
    ]
    for (
        raw_author,
        expected_cite,
        expected_in_text,
        expected_ref_author,
        expected_sort,
    ) in multi_cases:
        src = _source(raw_author)
        cat = HarvardCatalog.from_sources([src])
        assert cite_name(src, _STYLE) == expected_cite, raw_author
        assert cat.cite([{"source_id": "s1"}]) == expected_in_text, raw_author
        assert short_form(src) == expected_in_text, raw_author
        assert format_harvard_author(raw_author) == expected_ref_author, raw_author
        assert sort_name(src) == expected_sort, raw_author

    parsed = structured_authors("Smith, J., Jr. and Doe, J.")
    assert parsed == [
        {"family": "Smith", "given": "J.", "suffix": "Jr."},
        {"family": "Doe", "given": "J."},
    ]
    assert parse_authors("Smith, J., Jr. and Doe, J.") == ["Smith", "Doe"]
    assert parse_authors("Smith, J., Jr.; Doe, J.") == ["Smith", "Doe"]

    structured_src = {
        "source_id": "s1",
        "authors": [
            {"family": "King", "given": "Martin Luther", "suffix": "Jr."},
            {"family": "Doe", "given": "Jane"},
        ],
        "year": "2024",
        "title": "Civil dialogue",
    }
    cat = HarvardCatalog.from_sources([structured_src])
    assert cat.cite([{"source_id": "s1"}]) == "(King and Doe, 2024)"
    assert (
        format_reference(structured_src).text
        == "King, M.L., Jr. and Doe, J. (2024) Civil dialogue."
    )
    assert sort_name(structured_src) == "King"


def test_harvard_corporate_particles_and_apostrophes_unchanged() -> None:
    """Corporate authors, surname particles, and apostrophes remain intact."""
    corp_cases = [
        "Department for Environment, Food and Rural Affairs",
        "World Health Organization",
        "OECD",
        "HM Treasury",
    ]
    for org in corp_cases:
        src = _source(org)
        cat = HarvardCatalog.from_sources([src])
        assert cite_name(src, _STYLE) == org
        assert cat.cite([{"source_id": "s1"}]) == f"({org}, 2024)"
        assert format_harvard_author(org) == org
        assert sort_name(src) == org

    personal_cases = [
        ("Johannes van der Berg", "van der Berg", "van der Berg, J."),
        ("Maria de la Cruz", "de la Cruz", "de la Cruz, M."),
        ("Patrick O'Connor", "O'Connor", "O'Connor, P."),
    ]
    for raw_author, expected_cite, expected_ref in personal_cases:
        src = _source(raw_author)
        assert cite_name(src, _STYLE) == expected_cite
        assert format_harvard_author(raw_author) == expected_ref
        assert sort_name(src) == expected_cite


# ---------------------------------------------------------------------------
# 2. Strictly scoped space-after-hyphen PDF wrap fallback
# ---------------------------------------------------------------------------


def test_space_after_hyphen_wrap_positive_and_adversarial_negatives() -> None:
    """Space-after-hyphen fallback matches lowercase PDF wraps only and blocks all tampering."""
    source_text = (
        "Student surveys reported Good experience and under- standing of lecture content across "
        "three cohorts. Retention reached 12% in the baseline group, and instructors did not "
        "eliminate lab tutorials. Historical sections discussed post- War recovery and the "
        "foo- Bar protocol across 10- 20 participants in the non- 12 cohort."
    )

    # Positive: lowercase continuation after hyphen+space collapses cleanly.
    assert quote_appears_in_text(
        "Good experience and understanding of lecture",
        source_text,
    )

    # Adversarial negatives: statistics, negation, uppercase-after-hyphen, digit-adjacent, fabrication.
    adversarial_quotes = [
        "Retention reached 15% in the baseline group",
        "instructors did eliminate lab tutorials",
        "Historical sections discussed postwar recovery",
        "and the foobar protocol across",
        "protocol across 1020 participants in",
        "participants in the non12 cohort",
        "completely fabricated sentence from nowhere",
    ]
    for bad_quote in adversarial_quotes:
        assert not quote_appears_in_text(bad_quote, source_text), bad_quote

    # End-to-end through run_unified_gates
    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Lecture Evaluation",
                authors=("Smith, J.",),
                year="2024",
                locator="sources/lecture.pdf",
                printed_pages=("1",),
            ),
        )
    )
    ok_manuscript = _make_manuscript(
        'Students noted "Good experience and understanding of lecture" [@S1, p. 1].'
    )
    ok_report = run_unified_gates(
        ok_manuscript,
        evidence=evidence,
        source_texts_by_id={"S1": source_text},
        use_default_stylometry_profile=False,
    )
    assert "citation-quote-not-in-source" not in {f.code for f in ok_report.blockers}

    for bad_quote in adversarial_quotes:
        bad_manuscript = _make_manuscript(f'The study claimed "{bad_quote}" [@S1, p. 1].')
        bad_report = run_unified_gates(
            bad_manuscript,
            evidence=evidence,
            source_texts_by_id={"S1": source_text},
            use_default_stylometry_profile=False,
        )
        assert "citation-quote-not-in-source" in {f.code for f in bad_report.blockers}, bad_quote


def test_space_after_hyphen_fallback_is_linear_time() -> None:
    """Pathological repeated hyphens and spaces stay ReDoS-safe and linear-time."""
    pathological = ("a" + "- " * 2000 + "1") * 5
    started = time.monotonic()
    assert not quote_appears_in_text("fabricated quote here", pathological)
    assert (time.monotonic() - started) < 1.0


# ---------------------------------------------------------------------------
# 3. Cross-page running headers/footers stripping fallback
# ---------------------------------------------------------------------------


def test_cross_page_running_header_quote_passes_and_adversarial_cases_fail(
    tmp_path: Path,
) -> None:
    """Cross-page quote interrupted by repeated edge running headers/footers passes; tampering fails."""
    essay_root = tmp_path / "essay"
    sources_dir = essay_root / "sources"
    sources_dir.mkdir(parents=True)

    pages = [
        [
            "Author et al.: Running Title 1",
            "Introduction to Automated Detection",
            "Published in 2024. First page body discusses sensor calibration in detail.",
            "Journal Name, 23, 1-4",
        ],
        [
            "Author et al.: Running Title 2",
            "Section two outlines the longitudinal field deployment across regions.",
            "Early urban sensing networks showed that automated detection",
            "Journal Name, 23, 1-4",
        ],
        [
            "Author et al.: Running Title 3",
            "substantially reduced false alarms across winter monitoring stations.",
            "Subsequent calibration runs remained stable",
            "Non-repeating interior table note: baseline drift was 4.2 percent.",
            "throughout spring across all regional sensors.",
            "Journal Name, 23, 1-4",
        ],
        [
            "Author et al.: Running Title 4",
            "Concluding remarks summarize regional maintenance costs.",
            "Journal Name, 23, 1-4",
        ],
    ]
    pdf_path = sources_dir / "paper.pdf"
    pdf_path.write_bytes(make_standard_pdf(pages))

    opened = open_for_citation(pdf_path)
    # Primary text preserves headers/footers untouched.
    assert "Author et al.: Running Title 2" in opened.text
    assert "Journal Name, 23, 1-4" in opened.text
    assert opened.body_text
    assert "Author et al.: Running Title 2" not in opened.body_text
    assert "Author et al.: Running Title 3" not in opened.body_text
    assert "Journal Name, 23, 1-4" not in opened.body_text

    cross_page_quote = (
        "Early urban sensing networks showed that automated detection "
        "substantially reduced false alarms across winter monitoring stations."
    )

    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Automated Detection",
                authors=("Author, A.",),
                year="2024",
                locator="sources/paper.pdf",
                printed_pages=opened.printed_pages or ("1", "2", "3", "4"),
                quotes=(cross_page_quote,),
            ),
        )
    )

    # verify_and_open_evidence accepts the cross-page quote via the secondary edge-stripped fallback.
    verified = verify_and_open_evidence("MOD1004AA-1", evidence, base_dir=essay_root)
    assert verified.edge_stripped_texts_by_source_id.get("S1")

    loaded = load_verified_source_texts("MOD1004AA-1", verified.catalog, base_dir=essay_root)
    assert loaded.disk_blockers == ()
    assert loaded.edge_stripped_texts_by_source_id.get("S1")

    # Positive: continuous cross-page quote passes run_unified_gates cleanly.
    ok_manuscript = _make_manuscript(f'The authors found "{cross_page_quote}" [@S1, pp. 2-3].')
    ok_report = run_unified_gates(
        ok_manuscript,
        evidence=verified.catalog,
        gathered_texts=loaded.gathered_texts,
        source_texts_by_id=loaded.texts_by_source_id,
        edge_stripped_source_texts_by_id=loaded.edge_stripped_texts_by_source_id,
        disk_blockers=loaded.disk_blockers,
        use_default_stylometry_profile=False,
    )
    assert "citation-quote-not-in-source" not in {f.code for f in ok_report.blockers}

    # Negative 1: sentence split by a non-repeating interior body line must FAIL.
    skipped_interior = (
        "Subsequent calibration runs remained stable throughout spring across all regional sensors."
    )
    # Negative 2: cross-sentence stitch dropping words must FAIL.
    dropped_words = (
        "Early urban sensing networks automated detection "
        "substantially reduced false alarms across winter monitoring stations."
    )
    # Negative 3: fabricated word inside cross-page quote must FAIL.
    fabricated_word = (
        "Early urban sensing networks showed that automated detection "
        "dramatically reduced false alarms across winter monitoring stations."
    )
    for bad_quote in (skipped_interior, dropped_words, fabricated_word):
        bad_manuscript = _make_manuscript(f'The report stated "{bad_quote}" [@S1, pp. 2-3].')
        bad_report = run_unified_gates(
            bad_manuscript,
            evidence=verified.catalog,
            gathered_texts=loaded.gathered_texts,
            source_texts_by_id=loaded.texts_by_source_id,
            edge_stripped_source_texts_by_id=loaded.edge_stripped_texts_by_source_id,
            disk_blockers=loaded.disk_blockers,
            use_default_stylometry_profile=False,
        )
        assert "citation-quote-not-in-source" in {f.code for f in bad_report.blockers}, bad_quote


def test_cross_page_two_page_doc_does_not_strip_headers(tmp_path: Path) -> None:
    """A 2-page PDF never strips running headers because repetition threshold requires >= 3 pages."""
    essay_root = tmp_path / "essay2"
    sources_dir = essay_root / "sources"
    sources_dir.mkdir(parents=True)

    two_pages = [
        [
            "Author et al.: Running Title 1",
            "Early urban sensing networks showed that automated detection",
            "Journal Name, 23, 1-2",
        ],
        [
            "Author et al.: Running Title 2",
            "substantially reduced false alarms across winter monitoring stations.",
            "Journal Name, 23, 1-2",
        ],
    ]
    pdf_path = sources_dir / "short.pdf"
    pdf_path.write_bytes(make_standard_pdf(two_pages))

    opened = open_for_citation(pdf_path)
    assert opened.body_text == ""
    assert "Author et al.: Running Title 1" in strip_repeated_edge_headers(
        ["\n".join(p) for p in two_pages]
    )

    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Short Note",
                authors=("Author, A.",),
                year="2024",
                locator="sources/short.pdf",
                printed_pages=("1", "2"),
            ),
        )
    )
    loaded = load_verified_source_texts("MOD1004AA-1", evidence, base_dir=essay_root)
    assert loaded.edge_stripped_texts_by_source_id == {}

    cross_page_quote = (
        "Early urban sensing networks showed that automated detection "
        "substantially reduced false alarms across winter monitoring stations."
    )
    manuscript = _make_manuscript(f'The note claimed "{cross_page_quote}" [@S1, pp. 1-2].')
    report = run_unified_gates(
        manuscript,
        evidence=evidence,
        gathered_texts=loaded.gathered_texts,
        source_texts_by_id=loaded.texts_by_source_id,
        edge_stripped_source_texts_by_id=loaded.edge_stripped_texts_by_source_id,
        disk_blockers=loaded.disk_blockers,
        use_default_stylometry_profile=False,
    )
    assert "citation-quote-not-in-source" in {f.code for f in report.blockers}


def test_strip_repeated_edge_headers_preserves_interior_lines_and_strips_verified_folios() -> None:
    """Interior body lines are never stripped even when repeated; verified edge folios strip at >= 3 pages."""
    pages = [
        "\n".join(
            [
                "B. J. Schuit et al.: Automated detection 9074",
                "Lead line one.",
                "Repeated interior methodology sentence.",
                "Closing line one.",
                "Journal Name, 23, 9074–9077",
                "i",
            ]
        ),
        "\n".join(
            [
                "B. J. Schuit et al.: Automated detection 9075",
                "Lead line two.",
                "Repeated interior methodology sentence.",
                "Closing line two.",
                "Journal Name, 23, 9074–9077",
                "ii",
            ]
        ),
        "\n".join(
            [
                "B. J. Schuit et al.: Automated detection 9076",
                "Lead line three.",
                "Repeated interior methodology sentence.",
                "Closing line three.",
                "Journal Name, 23, 9074–9077",
                "iii",
            ]
        ),
    ]
    stripped = strip_repeated_edge_headers(pages, printed_pages=("i", "ii", "iii"))
    assert "B. J. Schuit et al." not in stripped
    assert "Journal Name, 23, 9074–9077" not in stripped
    assert "\nii\n" not in f"\n{stripped}\n"
    # Interior line (index 2 out of 6 non-empty lines) MUST stay intact on all 3 pages.
    assert stripped.count("Repeated interior methodology sentence.") == 3
