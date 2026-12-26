"""Permanent regression tests for realistic Red-Team fixes across research, voice, claim audit, and FSM."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from docx import Document
from helpers import open_sequence

from essay_writer.domain.claim_audit import contains_numeric_grade_prediction
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    StudentSeedNote,
    WordBand,
)
from essay_writer.domain.source_relevance import extract_best_passage, extract_full_page_text
from essay_writer.domain.stylometry import (
    blend_profiles,
    compute_stylometric_profile,
    esl_plain_profile,
)
from essay_writer.engine.evidence_verify import check_downloaded_pdfs
from essay_writer.engine.fsm import (
    apply_micro_writing_sheet,
    commit_section,
    next_section_slice,
    skip_micro_writing_sheet,
)
from essay_writer.research.download_state import (
    SavedPdfIndex,
    load_download_state,
    pdf_matches_row,
    save_download_state,
)
from essay_writer.research.downloads import classify_download, leftover_addresses, run_downloads
from essay_writer.research.resolvers import (
    _CROSSREF_BOOK_REPORT_FILTER,
    _gathered_title_or_doi,
    _surname,
    _title_matches,
)
from essay_writer.research.saved_sources import writer_sources_lines
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.voice_profile import (
    extract_sample_excerpts,
    save_voice_profile,
    scrub_voice_sample,
)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_retry_known_downloads_do_not_abort_as_idle_after_ten_minutes(workspace: Path) -> None:
    seq = open_sequence("POL401")
    stale = load_download_state(seq)
    stale["started_at"] = (datetime.now(UTC) - timedelta(minutes=25)).isoformat()
    stale["last_useful_at"] = (datetime.now(UTC) - timedelta(minutes=25)).isoformat()
    save_download_state(seq, stale)

    pdf_bytes = b"%PDF-1.4\n1 0 obj <<>> endobj\ntrailer <<>>\nstartxref\n0\n%%EOF\n"
    res = run_downloads(
        seq,
        [{"url": "https://repo.example.org/retry-paper.pdf", "doi": "10.1000/retry-ok"}],
        fetch=lambda _u: (200, "application/pdf", pdf_bytes),
        retry_known=True,
        now=None,
    )
    assert res["stop_reason"] != "idle"
    assert "https://repo.example.org/retry-paper.pdf" in res["fetched"]


def test_generic_pdf_filenames_and_disagreeing_dois_do_not_match_unrelated_papers(
    tmp_path: Path,
) -> None:
    generic = tmp_path / "article.pdf"
    climate = tmp_path / "climate.pdf"
    generic.write_bytes(b"%PDF-1.4\n%%EOF\n")
    climate.write_bytes(b"%PDF-1.4\n%%EOF\n")

    nature_row = {
        "doi": "10.1038/s41586-023-06123-4",
        "title": "Urban heat islands and biodiversity",
        "url": "https://www.nature.example.org/articles/s41586-023-06123-4.pdf",
    }
    climate_row = {
        "doi": "10.1016/j.gloenvcha.2023.102650",
        "title": "Global climate finance gaps in emerging markets",
        "url": "https://publisher.example.org/science/pii/S095937802300016X",
    }
    assert pdf_matches_row(generic, nature_row) is False
    assert pdf_matches_row(climate, climate_row) is False

    idx = SavedPdfIndex(
        [generic, climate],
        papers=[{"path": str(climate), "doi": "10.1000/paper-a", "title": "Different study"}],
    )
    assert idx.matches(nature_row) is False
    assert idx.matches(climate_row) is False


def test_classify_download_accepts_pdf_about_paywalls_and_read_gap_pdf_stays_retryable(
    workspace: Path,
) -> None:
    valid_pdf_about_paywalls = (
        b"%PDF-1.4\n/Title (Newspaper Paywalls and Digital Journalism)\n%%EOF\n"
    )
    assert classify_download(200, "application/pdf", valid_pdf_about_paywalls) == "paper"
    assert (
        classify_download(200, "text/html", b"<html>Subscribe to read past this paywall</html>")
        == "paywall"
    )

    seq = open_sequence("POL402")
    seq_dir = workspace / "Essay-writer" / "POL402" / "versions" / "1"
    SequenceStore(seq, db_path=seq_dir / "sequence.db").initialize()
    uploads = workspace / "uploads" / "POL402"
    uploads.mkdir(parents=True, exist_ok=True)
    broken = uploads / "10.1000_cut.pdf"
    broken.write_bytes(b"%PDF-1.4\ntruncated without eof")
    state = load_download_state(seq)
    state["failures"].append(
        {
            "url": "https://repo.example.org/cut.pdf",
            "doi": "10.1000/cut",
            "bucket": "read-gap",
            "attempts": 1,
            "path": "uploads/POL402/10.1000_cut.pdf",
        }
    )
    save_download_state(seq, state)
    leftovers = leftover_addresses(seq)
    assert any(row.get("url") == "https://repo.example.org/cut.pdf" for row in leftovers)


def test_retracted_sources_excluded_from_writer_lines_and_leftover_addresses(
    workspace: Path,
) -> None:
    seq = open_sequence("POL403")
    seq_dir = workspace / "Essay-writer" / "POL403" / "versions" / "1"
    SequenceStore(seq, db_path=seq_dir / "sequence.db").initialize()
    (seq_dir / "sources.json").write_text(
        json.dumps(
            {
                "written": True,
                "entries": [
                    {
                        "short_id": "S1",
                        "source_id": "S1",
                        "author": "Smith, J.",
                        "year": "2018",
                        "title": "Retracted study",
                        "retracted": True,
                    },
                    {
                        "short_id": "S2",
                        "source_id": "S2",
                        "author": "Chan, K.",
                        "year": "2023",
                        "title": "Valid transit study",
                    },
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    lines = writer_sources_lines(seq)
    assert all(not line.startswith("S1 ") for line in lines)
    assert any(line.startswith("S2 ") for line in lines)

    (seq_dir / "search-results.json").write_text(
        json.dumps(
            {
                "openalex": {
                    "hits": [
                        {
                            "doi": "10.1000/retracted-hit",
                            "title": "Bad paper",
                            "is_retracted": True,
                            "oa_url": "https://repo.example.org/retracted.pdf",
                        }
                    ]
                },
                "unpaywall": [
                    {
                        "doi": "10.1000/retracted-hit",
                        "oa_url": "https://repo.example.org/unpaywall-retracted.pdf",
                    },
                    {
                        "doi": "10.1000/good-hit",
                        "oa_url": "https://repo.example.org/unpaywall-good.pdf",
                    },
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    leftovers = leftover_addresses(seq)
    urls = {row.get("url") for row in leftovers}
    assert "https://repo.example.org/unpaywall-retracted.pdf" not in urls
    assert "https://repo.example.org/unpaywall-good.pdf" in urls


def test_resolver_multiline_titles_et_al_surnames_html_titles_and_conference_filter() -> None:
    title = "The Impact of Carbon Pricing on Industrial Decarbonization in Europe"
    pdf_text = (
        "The Impact of Carbon Pricing on\nIndustrial Decarbonization in Europe\nBy Jane Smith\n"
    )
    matched_title, _ = _gathered_title_or_doi({"title": title}, pdf_text)
    assert matched_title == title

    assert _surname("Smith et al.") == "Smith"
    assert _surname("Alice Smith, Bob Jones") == "Smith"
    assert _surname("van der Berg, J.") == _surname("Jan van der Berg")

    assert _title_matches(
        "Effects of CO2 on Escherichia coli",
        "Effects of CO<sub>2</sub> on <i>Escherichia coli</i>.",
    )
    assert _title_matches("Science & Policy in Europe", "Science &amp; Policy in Europe")
    for work_type in ("proceedings-article", "monograph", "posted-content"):
        assert f"type:{work_type}" in _CROSSREF_BOOK_REPORT_FILTER


def test_claim_audit_footer_pages_table_cells_hyphenation_and_anti_score_precision() -> None:
    footer_pdf = (
        "11\n"
        "Peak private car traffic fell 18 percent in the inner charging zone.\n"
        "No citywide ban on petrol vehicles was studied.\n"
        "12\n"
        "Bus lane speeds improved by 14 percent across central corridors.\n"
        "13\n"
    )
    block_12 = extract_full_page_text(footer_pdf, "12", max_page_chars=12_000)
    assert block_12 is not None
    assert "inner charging zone" in block_12
    assert "Bus lane speeds" not in block_12

    table_pdf = (
        "12\n"
        "Table 1: Sample size by city\n"
        "London\n"
        "450\n"
        "Peak private car traffic fell 18 percent across central corridors.\n"
        "13\n"
        "Next page text.\n"
    )
    table_block = extract_full_page_text(table_pdf, "12", max_page_chars=12_000)
    assert table_block is not None
    assert "Peak private car traffic fell 18 percent" in table_block

    cited_early_pdf = (
        "1\n"
        "Earlier work on tolling (see Brown, 2019, p. 12) argued revenues were unstable.\n"
        "12\n"
        "Actual page twelve empirical evidence on cordon tolling.\n"
    )
    page12 = extract_full_page_text(cited_early_pdf, "12", max_page_chars=12_000)
    assert page12 is not None
    assert "Actual page twelve empirical evidence" in page12

    hyphen_pdf = (
        "Outer commu-\n"
        "ters without rail\n"
        "links paid higher\n"
        "weekly travel\n"
        "costs after cor-\n"
        "don charges.\n"
    )
    kw = extract_best_passage(
        hyphen_pdf,
        "Outer commuters paid higher costs after cordon charges.",
        page=None,
        max_chars=600,
    ).text
    assert kw is not None
    assert "commuters" in kw and "cordon" in kw

    # False positives fixed: lowercase "a" and clinical/empirical metrics stay False.
    assert (
        contains_numeric_grade_prediction(
            "This essay would receive a stronger reception if Section 2 weighed Jones (2024)."
        )
        is False
    )
    assert (
        contains_numeric_grade_prediction(
            "Understanding the rubric grade is a helpful step before revising."
        )
        is False
    )
    assert (
        contains_numeric_grade_prediction(
            "The study found a mean depression score of 14.2 among respondents."
        )
        is False
    )
    assert (
        contains_numeric_grade_prediction(
            "18 out of 100 participants dropped out of the longitudinal trial."
        )
        is False
    )
    # False negatives fixed: real grade predictions return True.
    assert contains_numeric_grade_prediction("This essay would score 72%.") is True
    assert contains_numeric_grade_prediction("This draft deserves 72%.") is True
    assert contains_numeric_grade_prediction("This essay earns an A.") is True


def test_voice_profile_skips_toc_unicode_refs_strips_initial_pii_and_decodes_cp1252(
    tmp_path: Path,
) -> None:
    doc = Document()
    toc_p = doc.add_paragraph("References")
    toc_p.style = (
        doc.styles.add_style("TOC Heading", 1)
        if "TOC Heading" not in doc.styles
        else doc.styles["TOC Heading"]
    )
    doc.add_paragraph(
        "Municipal transport authorities must weigh peak-hour congestion relief against "
        "commuter affordability across outer districts when designing cordon pricing schemes."
    )
    doc.add_paragraph(
        "Müller, K. (2022) Energy Efficiency in Municipal Housing Stock: A Comparative "
        "Longitudinal Analysis of European Estates. Berlin: Springer Verlag, pp. 112-138."
    )
    docx_path = tmp_path / "sample.docx"
    doc.save(str(docx_path))
    excerpts = extract_sample_excerpts(docx_path)
    assert len(excerpts) == 1
    assert "Municipal transport authorities" in excerpts[0]
    assert "Müller" not in excerpts[0]

    pii_sample = (
        "Name: A. Smith\n"
        "Supervisor: Dr. Jane Smith\n"
        "Local councils often struggle to balance energy retrofits with heritage rules "
        "across dense residential neighbourhoods where older housing stock dominates.\n"
    )
    scrubbed = scrub_voice_sample(pii_sample)
    assert "A. Smith" not in scrubbed
    assert "Jane Smith" not in scrubbed
    assert "Local councils often struggle" in scrubbed

    cp1252_path = tmp_path / "win-essay.txt"
    cp1252_text = (
        "Urban housing policy \u2014 particularly around \u201caffordable\u201d estates costing \u00a3200m "
        "annually \u2014 requires sustained capital investment across metropolitan boroughs."
    )
    cp1252_path.write_bytes(cp1252_text.encode("cp1252"))
    cp_excerpts = extract_sample_excerpts(cp1252_path)
    assert len(cp_excerpts) == 1
    assert "Urban housing policy" in cp_excerpts[0]


def test_check_downloaded_pdfs_ignores_uploaded_brief_and_rubric_pdfs(workspace: Path) -> None:
    seq = open_sequence("POL404")
    uploads = workspace / "uploads" / "POL404"
    uploads.mkdir(parents=True, exist_ok=True)
    brief_pdf = uploads / "assignment-brief.pdf"
    rubric_pdf = uploads / "marking-rubric.pdf"
    brief_pdf.write_bytes(b"%PDF-1.4\nAssignment brief text\n%%EOF\n")
    rubric_pdf.write_bytes(b"%PDF-1.4\nMarking rubric text\n%%EOF\n")

    contract = AssignmentContract(
        brief_sha256=hashlib.sha256(brief_pdf.read_bytes()).hexdigest(),
        rubric_sha256=hashlib.sha256(rubric_pdf.read_bytes()).hexdigest(),
        genre="essay",
        question="Evaluate regional transport equity.",
        word_band=WordBand(1800, 2200, 2000),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Introduction",),
        rubric_criteria=(),
        gather_floor=2,
    )
    status = check_downloaded_pdfs(
        seq,
        contract=contract,
        candidate_papers=[{"title": "Transit Study", "doi": "10.1000/t1"}],
    )
    assert status["downloaded_count"] == 0
    assert status["needs_student_download"] is True


def test_fsm_global_voice_profile_seed_canonicalization_and_bullet_sheet_stability(
    workspace: Path,
) -> None:
    # 1. Global saved voice profile (esl_plain) is respected when skipping Micro Writing Sheet.
    save_voice_profile(mode="preset", preset="esl_plain")

    seq_id = "POL405-1"
    seq_dir = workspace / "Essay-writer" / "POL405" / "versions" / "1"
    seq_dir.mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id, db_path=seq_dir / "sequence.db")
    store.initialize()
    contract = AssignmentContract(
        brief_sha256=_sha256("brief"),
        rubric_sha256=None,
        genre="essay",
        question="Evaluate urban transit policy.",
        word_band=WordBand(50, 3000, 500),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Introduction",),
        rubric_criteria=(),
        gather_floor=1,
    )
    src_pdf = seq_dir / "sources" / "smith.pdf"
    src_pdf.parent.mkdir(parents=True, exist_ok=True)
    src_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                "S1",
                "Transit Equity",
                ("Smith, J.",),
                "2023",
                locator="sources/smith.pdf",
                printed_pages=("14",),
            ),
        )
    )
    graph = ClaimGraph(
        thesis_or_purpose="Targeted bus rebates make cordon pricing fairer for outer commuters.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-intro",
                claim_text="Bus rebates offset cordon costs.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="14"),),
            ),
        ),
    )
    store.save_contract(contract, actor="student")
    store.save_evidence(evidence, actor="student")
    store.save_claim_graph(graph, actor="student")
    store.approve_plan(actor="student")

    skip_micro_writing_sheet(store, actor="student")
    slice_skipped = next_section_slice(store)
    assert slice_skipped.voice_targets["mode"] == "esl_plain"

    # 2. Seed notes with heading name ("Introduction"), positional ("sec-1"), and "general"
    # canonicalize cleanly and do not trigger bogus voice-seed-dropped blockers.
    notes = (
        StudentSeedNote(
            note_id="seed-1",
            section_id="Introduction",
            kind="bullet",
            raw_text="bus rebates help outer commuters [@S1]",
            citation_ids=("S1",),
        ),
        StudentSeedNote(
            note_id="seed-2",
            section_id="general",
            kind="bullet",
            raw_text="pricing fairness matters across districts [@S1]",
            citation_ids=("S1",),
        ),
    )
    baseline = esl_plain_profile()
    prof1, ms1 = apply_micro_writing_sheet(store, notes, baseline_profile=baseline)
    prof2, _ms2 = apply_micro_writing_sheet(store, notes, baseline_profile=baseline)
    assert ms1.seed_notes[0].section_id == "sec-intro"
    assert prof1.sentence_len_mean == prof2.sentence_len_mean  # Idempotent on re-import!
    assert prof1.sentence_len_mean >= 14.0  # Bullets did not crush sentence cadence to 5 words!

    # Blending preserves at least one past-sample excerpt alongside the writing sheet.
    past = compute_stylometric_profile(
        [
            "Metropolitan planners frequently weigh congestion charges against public bus "
            "subsidies so lower-income commuters retain affordable peak-hour access."
        ],
        mode="student_samples",
    )
    sheet = compute_stylometric_profile(
        ["Bus rebates protect commuters.", "Rail links ease congestion."],
        mode="writing_sheet",
    )
    blended = blend_profiles(past, sheet)
    assert any("Metropolitan planners" in ex for ex in blended.scrubbed_excerpts)

    # Committing sec-intro satisfies both canonicalized and general seed notes cleanly.
    commit = commit_section(
        store,
        "sec-intro",
        "Introduction",
        "Bus rebates help outer commuters and pricing fairness matters across districts [@S1, p. 14].",
    )
    assert not any(b.code == "voice-seed-dropped" for b in commit.gate_report.blockers), (
        commit.gate_report.blockers
    )
