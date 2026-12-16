"""Tests for UK Harvard secondary citation ('cited in') support.

Covers marker parsing, ManuscriptIR/codec anchor extraction, Gate 1 honesty
verification and overuse advisory, Word .docx rendering and bibliography
compliance (unread primary sources never enter References), and Word
roll-forward round-trip re-linking.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document

from essay_writer.citations.writer_markers import (
    check_writer_text,
    marker_ids,
    mask_markers,
    parse_markers,
)
from essay_writer.domain.ir import (
    AssignmentContract,
    CitationAnchor,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    ManuscriptIR,
    WordBand,
)
from essay_writer.domain.manuscript_codec import (
    extract_citation_anchors,
    parse_section_markdown,
    strip_citation_markers,
)
from essay_writer.engine.gates import run_unified_gates
from essay_writer.engine.word_import import import_edited_word_manuscript
from essay_writer.word.render import read_citation_fields, render_word_document


def _make_contract() -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate urban transit pricing models.",
        word_band=WordBand(min_words=10, max_words=1000, target_words=150),
        cover_spec=CoverSpec(required_fields=(), anonymous_marking=False),
        required_headings=("Introduction",),
        rubric_criteria=(),
        gather_floor=1,
    )


def _make_evidence() -> EvidenceCatalog:
    return EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Modern Urban Transit Pricing",
                authors=("Smith, A.",),
                year="2022",
                doi="10.1000/smith.2022",
                locator="sources/smith-2022.pdf",
                printed_pages=("44", "45", "46", "47"),
                journal="Transport Policy",
                volume="12",
                issue="3",
                pages="40-58",
            ),
            EvidenceRecord(
                source_id="S2",
                title="Public Acceptance of Congestion Charges",
                authors=("Jones, B.",),
                year="2020",
                doi="10.1000/jones.2020",
                locator="sources/jones-2020.pdf",
                printed_pages=("10", "11", "12"),
                journal="Urban Studies",
                volume="57",
                issue="2",
                pages="10-25",
            ),
        )
    )


def _make_word_sources() -> list[dict[str, object]]:
    return [
        {
            "short_id": "S1",
            "source_id": "S1",
            "id": "S1",
            "author": "Smith, A.",
            "year": "2022",
            "title": "Modern Urban Transit Pricing",
            "container": "Transport Policy",
            "volume": "12",
            "issue": "3",
            "pages": "40-58",
            "doi": "10.1000/smith.2022",
        },
        {
            "short_id": "S2",
            "source_id": "S2",
            "id": "S2",
            "author": "Jones, B.",
            "year": "2020",
            "title": "Public Acceptance of Congestion Charges",
            "container": "Urban Studies",
            "volume": "57",
            "issue": "2",
            "pages": "10-25",
            "doi": "10.1000/jones.2020",
        },
    ]


# ---------------------------------------------------------------------------
# 1. Marker parsing (writer_markers.py)
# ---------------------------------------------------------------------------


def test_parse_secondary_markers_variants() -> None:
    text = (
        "Early demand models were static [Bloggs, 1995, cited in @S1, p. 45]. "
        "Joint work confirmed this [Bloggs and Lee, 1995, cited in @S1]. "
        "Multi-author reviews extended the claim [Bloggs et al., 1995, cited in @S1, pp. 45-47]. "
        "Direct support remains essential [@S2, p. 11]."
    )
    scan = parse_markers(text)
    assert scan.broken == ()
    assert len(scan.spans) == 4
    assert scan.ids == ("S1", "S2")
    assert marker_ids(text) == ["S1", "S2"]

    item0 = scan.spans[0].items[0]
    assert item0.source_id == "S1"
    assert item0.page == "45"
    assert item0.primary_author == "Bloggs"
    assert item0.primary_year == "1995"

    item1 = scan.spans[1].items[0]
    assert item1.source_id == "S1"
    assert item1.page == ""
    assert item1.primary_author == "Bloggs and Lee"
    assert item1.primary_year == "1995"

    item2 = scan.spans[2].items[0]
    assert item2.source_id == "S1"
    assert item2.page == "45-47"
    assert item2.primary_author == "Bloggs et al."
    assert item2.primary_year == "1995"

    item3 = scan.spans[3].items[0]
    assert item3.source_id == "S2"
    assert item3.page == "11"
    assert item3.primary_author is None
    assert item3.primary_year is None

    # Masked text must not trigger false author-year hits on Bloggs, 1995.
    assert "Bloggs" not in mask_markers(text)
    sources = _make_word_sources()
    assert check_writer_text(text, sources) is None


def test_parse_secondary_markers_rejects_malformed() -> None:
    malformed_cases = (
        "Missing year [Bloggs, cited in @S1].",
        "Missing author [, 1995, cited in @S1].",
        "Missing cited in [Bloggs, 1995, @S1].",
        "Zero source id [Bloggs, 1995, cited in @S0].",
        "Invalid year [Bloggs, 9999, cited in @S1].",
        "Wrong page label [Bloggs, 1995, cited in @S1, p. 45-47].",
        "Wrong range label [Bloggs, 1995, cited in @S1, pp. 45].",
        "Lowercase garbage [bloggs, 1995, cited in @S1].",
        "Dangling connector [Bloggs and, 1995, cited in @S1].",
        "Double cited in [Bloggs, 1995, cited in Smith, 2022, cited in @S1].",
    )
    for sample in malformed_cases:
        scan = parse_markers(sample)
        assert scan.broken, f"Expected malformed marker to be rejected: {sample}"
        issue = check_writer_text(sample, _make_word_sources())
        assert issue is not None and issue.code == "source-marker", sample


# ---------------------------------------------------------------------------
# 2. Domain codec & CitationAnchor round-trip (pure domain/)
# ---------------------------------------------------------------------------


def test_manuscript_codec_extracts_and_serializes_secondary_anchors() -> None:
    sentence = (
        "Static demand models dominated early forecasts [Bloggs, 1995, cited in @S1, p. 45] "
        "and recent evaluations confirmed shifts [@S2, p. 10]."
    )
    anchors = extract_citation_anchors(sentence)
    assert len(anchors) == 2

    sec_anchor, direct_anchor = anchors
    assert sec_anchor.source_id == "S1"
    assert sec_anchor.page == "45"
    assert sec_anchor.primary_author == "Bloggs"
    assert sec_anchor.primary_year == "1995"
    assert sec_anchor.raw_marker == "[Bloggs, 1995, cited in @S1, p. 45]"

    assert direct_anchor.source_id == "S2"
    assert direct_anchor.page == "10"
    assert direct_anchor.primary_author is None
    assert direct_anchor.primary_year is None

    # Backward-compatible serialization: None fields omitted on direct anchors, preserved on secondary.
    direct_dict = direct_anchor.to_dict()
    assert "primary_author" not in direct_dict
    assert "primary_year" not in direct_dict
    assert CitationAnchor.from_dict(direct_dict) == direct_anchor

    sec_dict = sec_anchor.to_dict()
    assert sec_dict["primary_author"] == "Bloggs"
    assert sec_dict["primary_year"] == "1995"
    assert CitationAnchor.from_dict(sec_dict) == sec_anchor

    # Stripping removes the full secondary bracket cleanly.
    stripped = strip_citation_markers(sentence)
    assert "Bloggs" not in stripped
    assert "@S1" not in stripped
    assert "Static demand models" in stripped


# ---------------------------------------------------------------------------
# 3. Gate 1 verification & overuse advisory (engine/gates.py)
# ---------------------------------------------------------------------------


def test_gate1_secondary_citation_passes_when_primary_surname_in_opened_pdf() -> None:
    contract = _make_contract()
    evidence = _make_evidence()
    body = (
        "Early road pricing frameworks relied on static demand assumptions "
        "[Bloggs, 1995, cited in @S1, p. 45]. "
        "Empirical corridor audits subsequently demonstrated dynamic mode shifts [@S1, p. 46]. "
        "Commuter surveys highlight clear sensitivity to fare caps [@S2, p. 10]. "
        "Revenue recycling into local bus fleets strengthens public approval [@S2, p. 11]. "
        "Integrated network governance reduces equity gaps across outer districts [@S2, p. 12]."
    )
    section = parse_section_markdown("sec-1", "Introduction", body)
    manuscript = ManuscriptIR(
        sequence_id="URB9200-1",
        revision=1,
        contract_sha256=contract.content_sha256(),
        evidence_sha256=evidence.catalog_sha256,
        title="Urban Transit Pricing Models",
        sections=(section,),
    )
    source_texts = {
        "S1": "As Bloggs (1995) originally argued, static demand curves understate mode shifts.",
        "S2": "Public acceptance of congestion pricing improves with visible bus investment.",
    }
    report = run_unified_gates(
        manuscript,
        contract=contract,
        evidence=evidence,
        source_texts_by_id=source_texts,
        use_default_stylometry_profile=False,
    )
    assert report.passed is True, report.blockers
    assert not any(f.code == "citation-secondary-unverified" for f in report.blockers)
    assert not any(f.code == "citation-secondary-overuse" for f in report.advisories)
    assert report.cited_ids == ("S1", "S2")


def test_gate1_secondary_citation_blocks_when_primary_surname_absent_from_pdf() -> None:
    contract = _make_contract()
    evidence = _make_evidence()
    body = (
        "Early road pricing frameworks relied on static demand assumptions "
        "[Bloggs, 1995, cited in @S1, p. 45]. "
        "Commuter surveys highlight clear sensitivity to fare caps [@S2, p. 10]. "
        "Revenue recycling into local bus fleets strengthens public approval [@S2, p. 11]. "
        "Integrated network governance reduces equity gaps across outer districts [@S2, p. 12]."
    )
    section = parse_section_markdown("sec-1", "Introduction", body)
    manuscript = ManuscriptIR(
        sequence_id="URB9200-1",
        revision=1,
        contract_sha256=contract.content_sha256(),
        evidence_sha256=evidence.catalog_sha256,
        title="Urban Transit Pricing Models",
        sections=(section,),
    )
    # Opened PDF for S1 never mentions Bloggs -> must refuse to fabricate 'cited in'.
    source_texts = {
        "S1": "Modern congestion pricing frameworks evaluate elastic commuter demand across zones.",
        "S2": "Public acceptance of congestion pricing improves with visible bus investment.",
    }
    report = run_unified_gates(
        manuscript,
        contract=contract,
        evidence=evidence,
        source_texts_by_id=source_texts,
        use_default_stylometry_profile=False,
    )
    assert report.passed is False
    blocker_codes = {f.code for f in report.blockers}
    assert "citation-secondary-unverified" in blocker_codes


def test_gate1_secondary_citation_blocks_unprinted_page_on_secondary_source() -> None:
    contract = _make_contract()
    evidence = _make_evidence()
    body = (
        "Early road pricing frameworks relied on static demand assumptions "
        "[Bloggs, 1995, cited in @S1, p. 999]. "
        "Commuter surveys highlight clear sensitivity to fare caps [@S2, p. 10]."
    )
    section = parse_section_markdown("sec-1", "Introduction", body)
    manuscript = ManuscriptIR(
        sequence_id="URB9200-1",
        revision=1,
        contract_sha256=contract.content_sha256(),
        evidence_sha256=evidence.catalog_sha256,
        title="Urban Transit Pricing Models",
        sections=(section,),
    )
    source_texts = {
        "S1": "As Bloggs (1995) originally argued, static demand curves understate mode shifts.",
        "S2": "Public acceptance of congestion pricing improves with visible bus investment.",
    }
    report = run_unified_gates(
        manuscript,
        contract=contract,
        evidence=evidence,
        source_texts_by_id=source_texts,
        use_default_stylometry_profile=False,
    )
    assert report.passed is False
    assert "citation-unprinted-page" in {f.code for f in report.blockers}


def test_gate1_secondary_overuse_advisory_for_count_and_ratio() -> None:
    contract = _make_contract()
    evidence = _make_evidence()
    source_texts = {
        "S1": (
            "Bloggs (1995), Carter (1998), and Patel (2001) each examined static demand curves "
            "in urban corridors."
        ),
        "S2": "Public acceptance of congestion pricing improves with visible bus investment.",
    }

    # Case A: >= 3 secondary citations even when ratio is <= 25% (3 / 12 = 25%).
    many_direct = " ".join(
        f"Direct corridor observation number {idx} confirmed elastic travel responses [@S2, p. 10]."
        for idx in range(1, 10)
    )
    body_count = (
        "First secondary point [Bloggs, 1995, cited in @S1, p. 45]. "
        "Second secondary point [Carter, 1998, cited in @S1, p. 46]. "
        "Third secondary point [Patel, 2001, cited in @S1, p. 47]. " + many_direct
    )
    ms_count = ManuscriptIR(
        sequence_id="URB9200-1",
        revision=1,
        contract_sha256=contract.content_sha256(),
        evidence_sha256=evidence.catalog_sha256,
        title="Urban Transit Pricing Models",
        sections=(parse_section_markdown("sec-1", "Introduction", body_count),),
    )
    report_count = run_unified_gates(
        ms_count,
        contract=contract,
        evidence=evidence,
        source_texts_by_id=source_texts,
        use_default_stylometry_profile=False,
    )
    assert report_count.passed is True
    assert "citation-secondary-overuse" in {f.code for f in report_count.advisories}

    # Case B: > 25% ratio even with < 3 secondary citations (2 / 5 = 40%).
    body_ratio = (
        "First secondary point [Bloggs, 1995, cited in @S1, p. 45]. "
        "Second secondary point [Carter, 1998, cited in @S1, p. 46]. "
        "Direct observation one [@S2, p. 10]. "
        "Direct observation two [@S2, p. 11]. "
        "Direct observation three [@S2, p. 12]."
    )
    ms_ratio = ManuscriptIR(
        sequence_id="URB9200-1",
        revision=1,
        contract_sha256=contract.content_sha256(),
        evidence_sha256=evidence.catalog_sha256,
        title="Urban Transit Pricing Models",
        sections=(parse_section_markdown("sec-1", "Introduction", body_ratio),),
    )
    report_ratio = run_unified_gates(
        ms_ratio,
        contract=contract,
        evidence=evidence,
        source_texts_by_id=source_texts,
        use_default_stylometry_profile=False,
    )
    assert report_ratio.passed is True
    assert "citation-secondary-overuse" in {f.code for f in report_ratio.advisories}


# ---------------------------------------------------------------------------
# 4. Word .docx rendering & Harvard bibliography verification
# ---------------------------------------------------------------------------


def test_word_render_secondary_citation_and_excludes_primary_from_references(
    tmp_path: Path,
) -> None:
    sources = _make_word_sources()
    draft = {
        "title": "Urban Transit Pricing Models",
        "sections": [
            {
                "heading": "Introduction",
                "paragraphs": [
                    "Early road pricing frameworks relied on static demand assumptions "
                    "[Bloggs, 1995, cited in @S1, p. 45]. "
                    "Joint foundational work reached a similar conclusion "
                    "[Bloggs and Lee, 1995, cited in @S1].",
                ],
            }
        ],
    }
    docx_bytes, word_count = render_word_document(draft, sources, {})
    assert word_count > 0

    docx_path = tmp_path / "secondary.docx"
    docx_path.write_bytes(docx_bytes)

    doc = Document(str(docx_path))
    all_paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    ref_idx = all_paras.index("References")
    body_text = "\n".join(all_paras[:ref_idx])
    ref_lines = all_paras[ref_idx + 1 :]

    # Cite Them Right UK Harvard in-text formatting.
    assert "(Bloggs, 1995, cited in Smith, 2022, p. 45)" in body_text
    assert "(Bloggs and Lee, 1995, cited in Smith, 2022)" in body_text

    # ONLY the opened secondary source (Smith, 2022) appears in References; NEVER Bloggs (1995).
    assert len(ref_lines) == 1
    assert "Smith, A." in ref_lines[0]
    assert "(2022)" in ref_lines[0]
    assert all("Bloggs" not in line for line in ref_lines)

    # Rendered reference paragraph italicises the journal title cleanly.
    ref_heading_idx = next(
        i for i, p in enumerate(doc.paragraphs) if p.text.strip() == "References"
    )
    ref_paras = [p for p in doc.paragraphs[ref_heading_idx + 1 :] if p.text.strip()]
    assert len(ref_paras) == 1
    assert any(r.italic and "Transport Policy" in (r.text or "") for r in ref_paras[0].runs)

    # read_citation_fields preserves secondary citation markers.
    field_read = read_citation_fields(docx_path, sources)
    assert "[Bloggs, 1995, cited in @S1, p. 45]" in field_read.markers
    assert "[Bloggs and Lee, 1995, cited in @S1]" in field_read.markers


# ---------------------------------------------------------------------------
# 5. Word .docx roll-forward round-trip (engine/word_import.py)
# ---------------------------------------------------------------------------


def test_word_import_round_trips_compiled_and_typed_secondary_citations(
    tmp_path: Path,
) -> None:
    contract = _make_contract()
    evidence = _make_evidence()
    sources = _make_word_sources()

    # Part A: Round-trip a compiled .docx containing Word CITATION fields for secondary cites.
    draft = {
        "title": "Urban Transit Pricing Models",
        "sections": [
            {
                "heading": "Introduction",
                "paragraphs": [
                    "Early frameworks assumed static demand [Bloggs, 1995, cited in @S1, p. 45]. "
                    "Later reviews confirmed elastic commuter shifts [@S2, p. 10]."
                ],
            }
        ],
    }
    docx_bytes, _ = render_word_document(draft, sources, {})
    compiled_path = tmp_path / "compiled.docx"
    compiled_path.write_bytes(docx_bytes)

    imported_compiled = import_edited_word_manuscript(
        compiled_path,
        sequence_id="URB9200-2",
        contract=contract,
        evidence=evidence,
        parent_manuscript=None,
    )
    assert imported_compiled.unrecognized_citations == ()
    assert imported_compiled.relinked_citations == 2
    rebuilt_body = " ".join(
        unit.text
        for sec in imported_compiled.manuscript.sections
        for para in sec.paragraphs
        for unit in para
    )
    assert "[Bloggs, 1995, cited in @S1, p. 45]" in rebuilt_body
    assert "[@S2, p. 10]" in rebuilt_body
    all_anchors = [
        anchor
        for sec in imported_compiled.manuscript.sections
        for para in sec.paragraphs
        for unit in para
        for anchor in unit.locked_citations
    ]
    sec_anchors = [a for a in all_anchors if a.primary_author is not None]
    assert len(sec_anchors) == 1
    assert sec_anchors[0].source_id == "S1"
    assert sec_anchors[0].page == "45"
    assert sec_anchors[0].primary_author == "Bloggs"
    assert sec_anchors[0].primary_year == "1995"

    # Part B: Student-edited plain-text .docx (no Word CITATION fields) with typed secondary cites.
    edited_doc = Document()
    edited_doc.add_heading("Introduction", level=1)
    edited_doc.add_paragraph(
        "Static demand models persisted for decades (Bloggs, 1995, cited in Smith, 2022, p. 45). "
        "Joint follow-ups also noted this (Bloggs and Lee, 1995, cited in Smith, 2022). "
        "Multi-author reviews added nuance (Bloggs et al., 1995, cited in Smith, 2022, pp. 45-47). "
        "Recent empirical work diverged (Jones, 2020, p. 11)."
    )
    edited_doc.add_heading("References", level=1)
    edited_doc.add_paragraph("Smith, A. (2022) 'Modern Urban Transit Pricing', Transport Policy.")
    edited_path = tmp_path / "edited_plain.docx"
    edited_doc.save(str(edited_path))

    imported_plain = import_edited_word_manuscript(
        edited_path,
        sequence_id="URB9200-3",
        contract=contract,
        evidence=evidence,
        parent_manuscript=None,
    )
    assert imported_plain.unrecognized_citations == ()
    assert imported_plain.relinked_citations == 4
    plain_body = " ".join(
        unit.text
        for sec in imported_plain.manuscript.sections
        for para in sec.paragraphs
        for unit in para
    )
    assert "[Bloggs, 1995, cited in @S1, p. 45]" in plain_body
    assert "[Bloggs and Lee, 1995, cited in @S1]" in plain_body
    assert "[Bloggs et al., 1995, cited in @S1, pp. 45-47]" in plain_body
    assert "[@S2, p. 11]" in plain_body

    # Part C: Unknown secondary source stays unrecognized honestly.
    unknown_doc = Document()
    unknown_doc.add_heading("Introduction", level=1)
    unknown_doc.add_paragraph(
        "Unverified claim (Bloggs, 1995, cited in UnopenedAuthor, 2024, p. 12)."
    )
    unknown_path = tmp_path / "unknown_secondary.docx"
    unknown_doc.save(str(unknown_path))

    imported_unknown = import_edited_word_manuscript(
        unknown_path,
        sequence_id="URB9200-4",
        contract=contract,
        evidence=evidence,
        parent_manuscript=None,
    )
    assert imported_unknown.relinked_citations == 0
    assert imported_unknown.unrecognized_citations


def test_secondary_citation_edge_cases_and_fail_closed_guards(tmp_path: Path) -> None:
    contract = _make_contract()
    evidence = _make_evidence()
    sources = _make_word_sources()

    # 1. Half-populated CitationAnchor raises ValueError.
    with pytest.raises(ValueError, match="primary_author"):
        CitationAnchor(source_id="S1", primary_author="Bloggs")
    with pytest.raises(ValueError, match="primary_year"):
        CitationAnchor(source_id="S1", primary_year="1995")

    # 2. Word-boundary guard: 'Lee' must not match inside 'sleep' or 'fleet',
    #    and missing PDF text fails closed.
    body_lee = (
        "Commuter fatigue studies noted elastic shifts [Lee, 1995, cited in @S1, p. 45]. "
        "Corridor evaluations confirmed mode changes [@S2, p. 10]."
    )
    ms_lee = ManuscriptIR(
        sequence_id="URB9200-5",
        revision=1,
        contract_sha256=contract.content_sha256(),
        evidence_sha256=evidence.catalog_sha256,
        title="Urban Transit Pricing Models",
        sections=(parse_section_markdown("sec-1", "Introduction", body_lee),),
    )
    rep_substr = run_unified_gates(
        ms_lee,
        contract=contract,
        evidence=evidence,
        source_texts_by_id={"S1": "Bus fleet capacity affects commuter sleep patterns."},
        use_default_stylometry_profile=False,
    )
    assert rep_substr.passed is False
    assert "citation-secondary-unverified" in {f.code for f in rep_substr.blockers}

    rep_empty_text = run_unified_gates(
        ms_lee,
        contract=contract,
        evidence=evidence,
        source_texts_by_id={},
        use_default_stylometry_profile=False,
    )
    assert rep_empty_text.passed is False
    assert "citation-secondary-unverified" in {f.code for f in rep_empty_text.blockers}

    # 3. Accented, apostrophe, and particle primary surnames match normalized PDF text,
    #    and exact 25% boundary (1/4) does not trigger overuse advisory.
    body_unicode = (
        "Earlier spatial models examined fare zones [O'Connor, 1995, cited in @S1, p. 45]. "
        "Corridor pricing lowered peak queues [@S1, p. 46]. "
        "Fare caps improved daily rail uptake [@S2, p. 10]. "
        "Bus reinvestment sustained voter approval [@S2, p. 11]."
    )
    ms_unicode = ManuscriptIR(
        sequence_id="URB9200-6",
        revision=1,
        contract_sha256=contract.content_sha256(),
        evidence_sha256=evidence.catalog_sha256,
        title="Urban Transit Pricing Models",
        sections=(parse_section_markdown("sec-1", "Introduction", body_unicode),),
    )
    rep_unicode = run_unified_gates(
        ms_unicode,
        contract=contract,
        evidence=evidence,
        source_texts_by_id={
            "S1": "As O\u2019Connor (1995) observed, zonal pricing alters commuter flows.",
            "S2": "Bus reinvestment sustained voter approval.",
        },
        use_default_stylometry_profile=False,
    )
    assert rep_unicode.passed is True, rep_unicode.blockers
    assert not any(f.code == "citation-secondary-overuse" for f in rep_unicode.advisories)

    # 4. Multi-item bracket combining direct and secondary citations renders and round-trips cleanly.
    draft_multi = {
        "title": "Urban Transit Pricing Models",
        "sections": [
            {
                "heading": "Introduction",
                "paragraphs": [
                    "Pricing outcomes vary across corridors "
                    "[@S2, p. 11; Bloggs, 1995, cited in @S1, p. 45]."
                ],
            }
        ],
    }
    docx_bytes, _ = render_word_document(draft_multi, sources, {})
    multi_path = tmp_path / "multi_secondary.docx"
    multi_path.write_bytes(docx_bytes)
    doc = Document(str(multi_path))
    paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    ref_idx = paras.index("References")
    body_rendered = "\n".join(paras[:ref_idx])
    ref_lines = paras[ref_idx + 1 :]
    assert "(Bloggs, 1995, cited in Smith, 2022, p. 45; Jones, 2020, p. 11)" in body_rendered
    assert len(ref_lines) == 2
    assert all("Bloggs" not in line for line in ref_lines)

    imported_multi = import_edited_word_manuscript(
        multi_path,
        sequence_id="URB9200-7",
        contract=contract,
        evidence=evidence,
        parent_manuscript=None,
    )
    assert imported_multi.unrecognized_citations == ()
    assert imported_multi.relinked_citations == 2
    imported_body = " ".join(
        unit.text
        for sec in imported_multi.manuscript.sections
        for para in sec.paragraphs
        for unit in para
    )
    assert "[Bloggs, 1995, cited in @S1, p. 45; @S2, p. 11]" in imported_body
