"""Regression and adversarial anti-fabrication tests for messy academic PDF quote matching."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

from helpers import make_standard_pdf

from essay_writer.citations.cite_open import open_for_citation
from essay_writer.citations.pdf_extract import normalize_page_text as _normalize_page_text
from essay_writer.citations.pdf_folio_extract import strip_repeated_edge_headers
from essay_writer.domain.ir import (
    CitationAnchor,
    EvidenceCatalog,
    EvidenceRecord,
    ManuscriptIR,
)
from essay_writer.domain.manuscript_codec import (
    normalize_quote_text,
    normalize_quote_text_with_hyphen_wraps,
    parse_section_markdown,
    quote_appears_in_text,
    strip_page_seam_boilerplate,
)
from essay_writer.domain.source_relevance import SourceGroundingIndex, extract_full_page_text
from essay_writer.engine.evidence_verify import load_verified_source_texts, verify_and_open_evidence
from essay_writer.engine.gates import _audit_unit_quotes, run_unified_gates


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _make_manuscript(body: str) -> ManuscriptIR:
    section = parse_section_markdown("sec-1", "Findings", body)
    return ManuscriptIR(
        sequence_id="PDFQ101-1",
        revision=1,
        contract_sha256=_sha256("contract"),
        evidence_sha256=_sha256("evidence"),
        title="PDF Quote Grounding Test",
        sections=(section,),
    )


def test_ligatures_soft_hyphens_and_irregular_pdf_spaces() -> None:
    """Ligatures (U+FB00-U+FB06), soft hyphens, and irregular PDF spaces normalize cleanly."""
    assert normalize_quote_text(
        "e\ufb00ect \ufb01ndings \ufb02ow o\ufb03ce ba\ufb04e \ufb05udy \ufb06udy"
    ) == ("effect findings flow office baffle study study")
    assert normalize_quote_text("eval\u00adu-\nation") == "evaluation"
    assert normalize_quote_text("evalu\u00ad\nation") == "evaluation"
    assert normalize_quote_text("evalu\u00ad \nation") == "evaluation"
    assert normalize_quote_text("eval\u00ad\u00a0\n  uation") == "evaluation"
    assert normalize_quote_text("eval\u00aduation") == "evaluation"
    assert normalize_quote_text("eval\u00ad uation") == "evaluation"
    assert normalize_quote_text("interven-\u00a0\n\u2009tion") == "intervention"
    assert normalize_quote_text_with_hyphen_wraps("interven- \ntion") == "intervention"
    assert (
        _normalize_page_text(
            "These \ufb01ndings and \ufb02ow from evalu\u00ad\nation had strong e\ufb00ects."
        )
        == "These findings and flow from evaluation had strong effects."
    )
    assert _normalize_page_text("Soft\u00adhyphen and evalu\u00ad \nation.") == (
        "Softhyphen and evaluation."
    )

    source = (
        "The \ufb01ndings reveal a clear \ufb02ow e\ufb00ect across the o\ufb03ce "
        "ba\ufb04es using\u00a0eval\u00adu-\nation\u2009protocols\u202fand\u205f"
        "interven- \ntion cohorts between 2015\u20132022 in the post- War review "
        "of 10- 20 trials with \u00adstanding\u2003\ufb06ructures."
    )
    assert quote_appears_in_text(
        "The findings reveal a clear flow effect across the office baffles using evaluation "
        "protocols and intervention cohorts between 2015-2022",
        source,
    )
    # Hyphen compounds with uppercase, digits, en-dash, and em-dash must never collapse.
    assert not quote_appears_in_text("postwar review", source)
    assert not quote_appears_in_text("1020 trials", source)
    assert quote_appears_in_text("2015-2022", source)
    assert not quote_appears_in_text("20152022", source)
    assert not quote_appears_in_text(
        "strong effect", "The model showed a strong \u2014 effect on retention."
    )
    assert not quote_appears_in_text(
        "strongeffect", "The model showed a strong\u2014effect on retention."
    )
    assert not quote_appears_in_text("20152022", "The model spanned 2015\u20132022 across cohorts.")


def test_bego_2024_ijstem_header_footer_cross_page_seam() -> None:
    """SpringerOpen/IJSTEM running header/footer splitting a sentence across pages 4-5 matches."""
    raw_bego = (
        "Bego et al. International Journal of STEM Education (2024) 11:23 Page 3 of 15\n"
        "Previous sections described the introductory physics course structure.\n"
        "Methods were approved prior to semester rollout.\n"
        "Bego et al. International Journal of STEM Education (2024) 11:23 Page 4 of 15\n"
        "Preliminary observations from the fall cohort were promising.\n"
        "These instructional scaffolds were found to significantly\n"
        "Bego et al. International Journal of STEM Education (2024) 11:23 Page 5 of 15\n"
        "improve conceptual retention among first-year engineering students.\n"
        "Follow-up surveys measured perceived cognitive load.\n"
        "Bego et al. International Journal of STEM Education (2024) 11:23 Page 6 of 15\n"
        "Final examination scores remained stable in control sections.\n"
    )
    cross_quote = (
        "These instructional scaffolds were found to significantly "
        "improve conceptual retention among first-year engineering students."
    )

    assert quote_appears_in_text(cross_quote, raw_bego)
    assert "Page 4 of 15" not in strip_page_seam_boilerplate(raw_bego)

    # Page extraction must stop cleanly at Page 5 of 15 (never leak Page 6 content into p. 4).
    p4_text = extract_full_page_text(raw_bego, "4")
    assert p4_text is not None
    assert "These instructional scaffolds" in p4_text
    assert "Final examination scores" not in p4_text

    idx = SourceGroundingIndex({"S1": raw_bego})
    # Cross-page quote cited as p. 4 (starts on page 4, finishes on page 5) and pp. 4-5 MUST PASS.
    assert idx.contains_quote_on_page("S1", "4", cross_quote) is True
    assert idx.contains_quote_on_page("S1", "4-5", cross_quote) is True

    # Unrelated page and wrong-page citations MUST FAIL.
    page5_only = "Follow-up surveys measured perceived cognitive load."
    page6_only = "Final examination scores remained stable in control sections."
    assert (
        idx.contains_quote_on_page("S1", "2", page5_only) is False
        or idx.contains_quote_on_page("S1", "3", page5_only) is False
    )
    assert idx.contains_quote_on_page("S1", "3", page5_only) is False
    assert idx.contains_quote_on_page("S1", "4", page5_only) is False
    assert idx.contains_quote_on_page("S1", "4", page6_only) is False

    # Also verify through gates._audit_unit_quotes.
    assert (
        _audit_unit_quotes(
            f'They reported "{cross_quote}" [@S1, p. 4].',
            (CitationAnchor(source_id="S1", page="4", raw_marker="[@S1, p. 4]"),),
            idx,
            section_id="sec-1",
            sentence_id="s-1",
        )
        == []
    )
    assert (
        _audit_unit_quotes(
            f'They reported "{cross_quote}" [@S1, pp. 4-5].',
            (CitationAnchor(source_id="S1", page="4-5", raw_marker="[@S1, pp. 4-5]"),),
            idx,
            section_id="sec-1",
            sentence_id="s-1",
        )
        == []
    )
    wrong_page_findings = _audit_unit_quotes(
        f'They reported "{page6_only}" [@S1, p. 4].',
        (CitationAnchor(source_id="S1", page="4", raw_marker="[@S1, p. 4]"),),
        idx,
        section_id="sec-1",
        sentence_id="s-2",
    )
    assert [f.code for f in wrong_page_findings] == ["citation-quote-not-in-source"]


def test_bego_2024_footer_layout_and_real_pdf_end_to_end(tmp_path: Path) -> None:
    """Real PDF with 3-line SpringerOpen footer, ligatures, soft hyphens, and cross-page quote."""
    essay_root = tmp_path / "essay"
    sources_dir = essay_root / "sources"
    sources_dir.mkdir(parents=True)

    pages = [
        [
            "Introduction to Worked Examples",
            "Results of the study",
            "Page 4 showed improvement in earlier cohorts.",
            "Bego et al. International Journal of STEM Education (2024) 11:23",
            "Page 1 of 4",
            "https://doi.org/10.1186/s40594-024-00480-9",
        ],
        [
            "Methodological overview for the fall intervention.",
            "These instructional scaffolds produced clear findings across",
            "Bego et al. International Journal of STEM Education (2024) 11:23",
            "Page 2 of 4",
            "https://doi.org/10.1186/s40594-024-00480-9",
        ],
        [
            "the eval\u00adu- ",
            "ation cohort and lowered cognitive effect variability.",
            "Additional control data remained flat.",
            "Bego et al. International Journal of STEM Education (2024) 11:23",
            "Page 3 of 4",
            "https://doi.org/10.1186/s40594-024-00480-9",
        ],
        [
            "Concluding remarks summarize future work.",
            "Bego et al. International Journal of STEM Education (2024) 11:23",
            "Page 4 of 4",
            "https://doi.org/10.1186/s40594-024-00480-9",
        ],
    ]
    pdf_path = sources_dir / "bego2024.pdf"
    pdf_path.write_bytes(make_standard_pdf(pages))

    opened = open_for_citation(pdf_path)
    assert opened.body_text
    assert "Bego et al. International Journal of STEM Education" not in opened.body_text
    assert "Page 2 of 4" not in opened.body_text
    assert "https://doi.org/10.1186/s40594-024-00480-9" not in opened.body_text
    # Interior single-occurrence body lines must NOT be stripped.
    assert "Results of the study" in opened.body_text
    assert "Page 4 showed improvement in earlier cohorts." in opened.body_text

    quote = (
        "These instructional scaffolds produced clear findings across "
        "the evaluation cohort and lowered cognitive effect variability."
    )
    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="STEM Scaffolds",
                authors=("Bego, C. R.",),
                year="2024",
                locator="sources/bego2024.pdf",
                printed_pages=("1", "2", "3", "4"),
                quotes=(quote,),
            ),
        )
    )
    verified = verify_and_open_evidence("PDFQ101-1", evidence, base_dir=essay_root)
    loaded = load_verified_source_texts("PDFQ101-1", verified.catalog, base_dir=essay_root)
    assert loaded.disk_blockers == ()

    report = run_unified_gates(
        _make_manuscript(f'Bego et al. found "{quote}" [@S1, pp. 2-3].'),
        evidence=verified.catalog,
        gathered_texts=loaded.gathered_texts,
        source_texts_by_id=loaded.texts_by_source_id,
        edge_stripped_source_texts_by_id=loaded.edge_stripped_texts_by_source_id,
        disk_blockers=loaded.disk_blockers,
        use_default_stylometry_profile=False,
    )
    assert "citation-quote-not-in-source" not in {f.code for f in report.blockers}

    report_single_page = run_unified_gates(
        _make_manuscript(f'Bego et al. found "{quote}" [@S1, p. 2].'),
        evidence=verified.catalog,
        gathered_texts=loaded.gathered_texts,
        source_texts_by_id=loaded.texts_by_source_id,
        edge_stripped_source_texts_by_id=loaded.edge_stripped_texts_by_source_id,
        disk_blockers=loaded.disk_blockers,
        use_default_stylometry_profile=False,
    )
    assert "citation-quote-not-in-source" not in {f.code for f in report_single_page.blockers}

    # Unrelated page citation on the real PDF must be refused.
    report_wrong_page = run_unified_gates(
        _make_manuscript(
            'Bego et al. noted "Concluding remarks summarize future work." [@S1, p. 1].'
        ),
        evidence=verified.catalog,
        gathered_texts=loaded.gathered_texts,
        source_texts_by_id=loaded.texts_by_source_id,
        edge_stripped_source_texts_by_id=loaded.edge_stripped_texts_by_source_id,
        disk_blockers=loaded.disk_blockers,
        use_default_stylometry_profile=False,
    )
    assert "citation-quote-not-in-source" in {f.code for f in report_wrong_page.blockers}


def test_van_gog_2015_springer_headers_and_column_wraps() -> None:
    """Springer Educational Psychology Review headers + trailing-space/soft hyphens + ligatures."""
    pages = [
        "\n".join(
            [
                "Educ Psychol Rev (2015) 27:245–264",
                "DOI 10.1007/s10648-014-9294-x",
                "First page abstract discusses example-based learning.",
                "1 3",
            ]
        ),
        "\n".join(
            [
                "246   T. van Gog et al.",
                "Body context on page 246 explains worked examples.",
                "The interven- \ntion improved \ufb01ndings and \ufb02ow during",
                "1 3",
            ]
        ),
        "\n".join(
            [
                "Educ Psychol Rev (2015) 27:245–264   247",
                "eval\u00adu-\nation trials with large transfer e\ufb00ects.",
                "Unrelated closing paragraph on page 247.",
                "1 3",
            ]
        ),
        "\n".join(
            [
                "248   T. van Gog et al.",
                "General discussion covers classroom implementation.",
                "1 3",
            ]
        ),
    ]
    stripped = strip_repeated_edge_headers(pages, printed_pages=("245", "246", "247", "248"))
    assert "Educ Psychol Rev" not in stripped
    assert "246   T. van Gog et al." not in stripped
    assert "1 3" not in stripped
    assert quote_appears_in_text(
        "The intervention improved findings and flow during evaluation trials with large transfer effects.",
        stripped,
    )

    # Also test raw form-feed separated text directly through quote_appears_in_text & SourceGroundingIndex.
    raw_ff = "\f".join(pages)
    quote = (
        "The intervention improved findings and flow during "
        "evaluation trials with large transfer effects."
    )
    assert quote_appears_in_text(quote, raw_ff)
    idx = SourceGroundingIndex({"S1": raw_ff})
    assert idx.contains_quote("S1", quote) is True


def test_adversarial_anti_fabrication_guards_across_page_seams() -> None:
    """Negation across page breaks, ellipsis negation, polarity flips, numbers, stitching, and body lines."""
    # 1. Negation cue immediately before a page break / header interruption MUST block quote.
    neg_page_seam = (
        "--- Page 4 ---\n"
        "In the delayed post-test, the intervention did not\n"
        "Bego et al. International Journal of STEM Education (2024) 11:23 Page 4 of 15\n"
        "--- Page 5 ---\n"
        "Bego et al. International Journal of STEM Education (2024) 11:23 Page 5 of 15\n"
        "improve learning outcomes in the treatment group.\n"
    )
    assert not quote_appears_in_text(
        "improve learning outcomes in the treatment group", neg_page_seam
    )
    assert quote_appears_in_text(
        "did not improve learning outcomes in the treatment group", neg_page_seam
    )
    idx_neg = SourceGroundingIndex({"S1": neg_page_seam})
    assert idx_neg.contains_quote_on_page("S1", "4", "improve learning outcomes") is False
    assert idx_neg.contains_quote_on_page("S1", "4-5", "improve learning outcomes") is False
    assert (
        idx_neg.contains_quote_on_page(
            "S1", "4", "did not improve learning outcomes in the treatment group"
        )
        is True
    )

    # 2. Inline soft hyphen after negation cue MUST NOT merge away negation boundary.
    assert not quote_appears_in_text(
        "improve learning outcomes",
        "The intervention did not\u00ad really improve learning outcomes.",
    )

    # 3. Negation excised inside an ellipsis gap MUST FAIL.
    ellipsis_src = "The pilot study found no measurable gain that raised retention scores."
    assert not quote_appears_in_text("The pilot study ... raised retention scores.", ellipsis_src)

    # 4. Question-mark polarity flip MUST FAIL.
    q_src = "Did worked examples improve delayed transfer performance?"
    assert not quote_appears_in_text(
        "Did worked examples improve delayed transfer performance.", q_src
    )
    assert quote_appears_in_text("Did worked examples improve delayed transfer performance?", q_src)

    # 5. Altered numbers / percentages / p-values MUST FAIL.
    num_src = "Completion rose to 42% (p = .05) across the cohort."
    assert not quote_appears_in_text("Completion rose to 24% (p = .05) across the cohort.", num_src)
    assert not quote_appears_in_text("Completion rose to 42% (p = .01) across the cohort.", num_src)
    assert quote_appears_in_text("Completion rose to 42% (p = .05) across the cohort.", num_src)

    # 6. Fabricated sentence stitched from distant non-adjacent paragraphs MUST FAIL.
    distant_src = (
        "--- Page 1 ---\n"
        "First paragraph introduces collaborative inquiry methods.\n\n"
        + (
            "Second paragraph discusses unrelated administrative scheduling across departments. "
            * 6
        )
        + "\n\nThird paragraph reports grading rubric changes.\n\n"
        "--- Page 4 ---\n"
        "Later findings report higher attendance rates.\n"
    )
    assert not quote_appears_in_text(
        "collaborative inquiry methods higher attendance rates", distant_src
    )
    assert not quote_appears_in_text(
        "collaborative inquiry methods ... higher attendance rates", distant_src
    )

    # 7. Single-page header-like body sentences in the middle of a page MUST NOT be stripped.
    body_like_src = (
        "--- Page 1 ---\n"
        "Opening context for the empirical review.\n"
        "Results of the study\n"
        "Page 4 showed improvement across all rural sites.\n"
        "Closing remarks for page one.\n"
        "--- Page 2 ---\n"
        "Independent discussion on page two.\n"
    )
    stripped = strip_page_seam_boilerplate(body_like_src)
    assert "Results of the study" in stripped
    assert "Page 4 showed improvement across all rural sites." in stripped
    assert not quote_appears_in_text(
        "Opening context for the empirical review. Closing remarks for page one.", body_like_src
    )


def test_linear_time_on_100kb_adversarial_inputs() -> None:
    """Normalization, seam stripping, and quote matching stay linear-time on 100 KB inputs."""
    payload = (
        "word-\u00a0 \nnext " * 3500
        + "a\u00ad " * 3500
        + "Bego et al. Journal (2024) 11:23 Page 1 of 100\n"
        + ("z-" * 20000)
        + "\nPage 2 of 100\n"
        + ("\u2009\u202f\ufb01" * 5000)
    )
    assert len(payload) >= 100_000
    started = time.process_time()
    _ = normalize_quote_text(payload)
    _ = normalize_quote_text_with_hyphen_wraps(payload)
    _ = strip_page_seam_boilerplate(payload)
    assert not quote_appears_in_text("completely fabricated absent phrase", payload)
    elapsed = time.process_time() - started
    assert elapsed < 2.0, f"Adversarial 100 KB processing took {elapsed:.3f}s"


def test_security_review_regressions_negation_folio_stitching_dos_and_bare_of() -> None:
    """Regression coverage for negation/body erasure, folio safety, contiguity, fusion, DoS, and bare N of M."""
    from essay_writer.domain.manuscript_codec import (
        is_page_of_footer_layout,
        join_soft_hyphen_wraps,
        parse_page_of_line,
        quote_crosses_page_seam,
    )

    # 1a. Repeated short negation edge lines ("not" / "did not") across chunks MUST be preserved.
    neg_edge_src = (
        "--- Page 1 ---\n"
        "The intervention did not\n"
        "reduce anxiety symptoms in the sample.\n"
        "--- Page 2 ---\n"
        "The intervention did not\n"
        "improve sleep quality in the cohort.\n"
        "--- Page 3 ---\n"
        "The intervention did not\n"
        "lower blood pressure at follow-up.\n"
    )
    stripped_neg = strip_page_seam_boilerplate(neg_edge_src)
    assert stripped_neg.count("The intervention did not") == 3
    assert not quote_appears_in_text("reduce anxiety symptoms in the sample", neg_edge_src)

    # 1b. Standalone quantitative number "42" near a chunk edge MUST be preserved (not dropped as folio).
    num_edge_src = (
        "--- Page 1 ---\n"
        "Participants scored above threshold.\n"
        "42\n"
        "--- Page 2 ---\n"
        "Control group remained near baseline.\n"
        "42\n"
        "--- Page 3 ---\n"
        "Longitudinal follow-up completed cleanly.\n"
        "42\n"
    )
    stripped_num = strip_page_seam_boilerplate(num_edge_src)
    assert stripped_num.count("\n42") == 3 or stripped_num.splitlines().count("42") == 3

    # 1c. Merged prose before "Page 1 of 4" without header metadata/separator MUST NOT be discarded.
    assert parse_page_of_line("The drug did not work Page 1 of 4") is None
    merged_src = (
        "The drug did not work Page 1 of 4\n"
        "Follow-up testing was discontinued.\n"
        "Page 2 of 4\n"
        "Secondary outcomes showed no benefit.\n"
    )
    assert "The drug did not work" in strip_page_seam_boilerplate(merged_src)
    assert not quote_appears_in_text("work Follow-up testing was discontinued", merged_src)

    # 2. Non-contiguous page range "2-20" and missing-interior-page range "2-4" (no page 3) MUST fail.
    gapped_src = (
        "--- Page 2 ---\n"
        "Early trials observed stable adherence across clinics.\n"
        "--- Page 4 ---\n"
        "Later cohorts reported declining retention rates.\n"
        "--- Page 20 ---\n"
        "Appendix lists supplementary survey instruments.\n"
    )
    idx_gap = SourceGroundingIndex({"S1": gapped_src})
    assert (
        idx_gap.contains_quote_on_page(
            "S1",
            "2-20",
            "stable adherence across clinics. Appendix lists supplementary survey instruments.",
        )
        is False
    )
    assert (
        idx_gap.contains_quote_on_page(
            "S1",
            "2-4",
            "stable adherence across clinics. Later cohorts reported declining retention rates.",
        )
        is False
    )
    eleven_page_gapped_src = "\n".join(
        f"--- Page {p} ---\nSection text for page {p} remains distinct."
        for p in range(2, 13)
        if p != 5
    )
    idx_11_gap = SourceGroundingIndex({"S1": eleven_page_gapped_src})
    assert (
        idx_11_gap.contains_quote_on_page(
            "S1",
            "2-12",
            "Section text for page 4 remains distinct. Section text for page 6 remains distinct.",
        )
        is False
    )

    # 3. Negation word-fusion across soft/hard/Unicode hyphen linebreaks, inline spaces, and seams.
    assert "notreduce" not in join_soft_hyphen_wraps("The trial did not\u00ad\nreduce errors.")
    assert "notreduce" not in normalize_quote_text("The trial did not\u00ad\nreduce errors.")
    assert not quote_appears_in_text("reduce errors", "The trial did not\u00ad\nreduce errors.")
    for hard_neg_src in (
        "The drug did not-\nreduce mortality in trials.",
        "The drug did not\u2010\nreduce mortality in trials.",
        "The drug did not- reduce mortality in trials.",
    ):
        assert "notreduce" not in normalize_quote_text(hard_neg_src), hard_neg_src
        assert "notreduce" not in normalize_quote_text_with_hyphen_wraps(hard_neg_src), hard_neg_src
        assert not quote_appears_in_text("mortality in trials.", hard_neg_src), hard_neg_src
        assert not quote_appears_in_text("The drug did ... mortality in trials.", hard_neg_src), (
            hard_neg_src
        )
    assert not quote_crosses_page_seam(
        "notimprove learning", "The intervention did not\u00ad", "improve learning."
    )
    assert not quote_crosses_page_seam(
        "improve learning", "The intervention did not\u00ad", "improve learning."
    )
    assert quote_crosses_page_seam(
        "did not improve learning", "The intervention did not\u00ad", "improve learning."
    )

    # 4. 1,000+ form-feed chunk flood stays linear-time (< 2.0s).
    flood = "\f".join(f"h{i} alpha beta gamma\nbody {i}\nf{i} delta" for i in range(1200))
    started = time.process_time()
    _ = strip_page_seam_boilerplate(flood)
    elapsed = time.process_time() - started
    assert elapsed < 2.0, f"1200-chunk flood took {elapsed:.3f}s"

    # 5a. Bare "N of M" survey/table lines MUST NOT hijack standalone folios.
    survey_src = (
        "1\n"
        "Survey item summary on page one.\n"
        "3 of 10\n"
        "2\n"
        "Detailed regression table on page two.\n"
        "4 of 10\n"
        "3\n"
        "Concluding remarks on page three.\n"
    )
    p2 = extract_full_page_text(survey_src, "2")
    assert p2 is not None
    assert "Detailed regression table on page two." in p2
    assert "Survey item summary" not in p2

    # 5b. Header-style Page N of M with title line + trailing meta line MUST NOT flip to footer layout.
    header_with_meta = [
        "Article Title",
        "Page 1 of 2",
        "Body paragraph on page one.",
        "Page 2 of 2",
        "https://doi.org/10.1000/example",
    ]
    assert is_page_of_footer_layout(header_with_meta, [1, 3]) is False


def test_pdfium_soft_hyphen_sentinels_join_and_preserve_negation() -> None:
    """PDFium \\x02 and \\ufffe soft-hyphen sentinels join wraps without spaces or negation fusion."""
    from essay_writer.citations.pdf_grounding_helpers import _join_visual_lines

    for marker in ("\x02", "\ufffe"):
        joined_lines = _join_visual_lines(
            [
                (60.0, 720.0, 120.0, 732.0, "More gen"),
                (120.0, 720.0, 124.0, 732.0, marker),
                (60.0, 704.0, 160.0, 716.0, "erally, massed"),
            ]
        )
        assert joined_lines == [f"More gen{marker}", "erally, massed"]
        assert _normalize_page_text("\n".join(joined_lines)) == "More generally, massed"

        # Inline sentinel (with or without following space).
        assert _normalize_page_text(f"gen{marker}erally") == "generally"
        assert _normalize_page_text(f"gen{marker} erally") == "generally"

        # Anti-fabrication: negation word before soft-hyphen wrap must NEVER fuse.
        neg_wrap = f"The trial did not{marker}\nreduce errors."
        normalized_neg = _normalize_page_text(neg_wrap)
        assert normalized_neg == "The trial did not reduce errors."
        assert "notreduce" not in normalized_neg
        assert not quote_appears_in_text("reduce errors.", normalized_neg)

        neg_inline_ws = f"The trial did not{marker} reduce errors."
        assert _normalize_page_text(neg_inline_ws) == "The trial did not reduce errors."

        # Visual-line fragment split before marker after a negation word stays separated.
        neg_visual = _join_visual_lines(
            [
                (60.0, 720.0, 140.0, 732.0, "The trial did not"),
                (140.0, 720.0, 144.0, 732.0, marker),
                (60.0, 704.0, 140.0, 716.0, "reduce errors."),
            ]
        )
        assert _normalize_page_text("\n".join(neg_visual)) == "The trial did not reduce errors."

        # Stray sentinel not followed by a letter strips cleanly without corrupting punctuation.
        assert _normalize_page_text(f"word{marker} ") == "word "
        assert _normalize_page_text(f"word{marker}.") == "word."
        stray_visual = _join_visual_lines(
            [
                (60.0, 720.0, 90.0, 732.0, "word"),
                (90.0, 720.0, 94.0, 732.0, marker),
            ]
        )
        assert _normalize_page_text("\n".join(stray_visual)) == "word"

        # Negation AFTER sentinel (linebreak, inline ws, visual line).
        assert _normalize_page_text(f"The trial did{marker}\nnot reduce errors.") == (
            "The trial did not reduce errors."
        )
        assert _normalize_page_text(f"The trial did{marker} not reduce errors.") == (
            "The trial did not reduce errors."
        )
        neg_after_visual = _join_visual_lines(
            [
                (60.0, 720.0, 120.0, 732.0, "The trial did"),
                (120.0, 720.0, 124.0, 732.0, marker),
                (124.0, 720.0, 220.0, 732.0, "not reduce errors."),
            ]
        )
        assert _normalize_page_text("\n".join(neg_after_visual)) == (
            "The trial did not reduce errors."
        )

        # Multi-word negation cues split by soft-hyphen sentinel MUST preserve the space.
        for first, second in (("failed", "to"), ("unable", "to"), ("lack", "of")):
            assert _normalize_page_text(f"The study {first}{marker}\n{second} converge.") == (
                f"The study {first} {second} converge."
            )
            assert _normalize_page_text(f"The study {first}{marker} {second} converge.") == (
                f"The study {first} {second} converge."
            )

        # Leading sentinel attached to the next token MUST NOT suppress the separating space.
        leading_always = _join_visual_lines(
            [
                (60.0, 720.0, 140.0, 732.0, "The trial did not"),
                (140.0, 720.0, 240.0, 732.0, f"{marker}always reduce errors."),
            ]
        )
        assert _normalize_page_text("\n".join(leading_always)) == (
            "The trial did not always reduce errors."
        )
        leading_reduce = _join_visual_lines(
            [
                (60.0, 720.0, 140.0, 732.0, "The trial did not"),
                (140.0, 720.0, 220.0, 732.0, f"{marker}reduce errors."),
            ]
        )
        assert _normalize_page_text("\n".join(leading_reduce)) == (
            "The trial did not reduce errors."
        )

        # Repeated sentinels, CRLF, Unicode whitespace, and uppercase word after sentinel.
        assert _normalize_page_text(f"gen{marker}{marker}\nerally") == "generally"
        assert _normalize_page_text(f"The trial did not{marker}{marker}\nreduce errors.") == (
            "The trial did not reduce errors."
        )
        assert _normalize_page_text(f"The trial did{marker}{marker}\nnot reduce errors.") == (
            "The trial did not reduce errors."
        )
        assert _normalize_page_text(f"method{marker}\r\nology") == "methodology"
        for ws in ("\u00a0", "\u2009", "\u202f"):
            assert _normalize_page_text(f"gen{marker}{ws}erally") == "generally"
            assert _normalize_page_text(f"not{marker}{ws}reduce") == "not reduce"
            assert _normalize_page_text(f"did{marker}{ws}not") == "did not"
        assert _normalize_page_text(f"not{marker}\nReduce") == "not Reduce"

        # Straight and curly apostrophe n't contractions before soft-hyphen wraps stay separated.
        assert _normalize_page_text(f"didn't{marker}\nreduce errors.") == "didn't reduce errors."
        assert (
            _normalize_page_text(f"didn\u2019t{marker}\nreduce errors.")
            == "didn\u2019t reduce errors."
        )

    # Cross-page seams preserve right-word negation and split multi-word negation cues.
    from essay_writer.domain.manuscript_codec import quote_crosses_page_seam

    assert not quote_crosses_page_seam("didnot reduce", "The trial did\u00ad", "not reduce errors.")
    assert quote_crosses_page_seam("did not reduce", "The trial did\u00ad", "not reduce errors.")
    assert not quote_crosses_page_seam(
        "failedto converge", "The study failed\u00ad", "to converge."
    )
    assert quote_crosses_page_seam("failed to converge", "The study failed\u00ad", "to converge.")


def test_page_seam_reexports_and_leaf_helpers() -> None:
    """Moved page-seam and quote-normalization helpers match manuscript_codec re-exports by identity."""
    from essay_writer.domain import manuscript_codec, page_seam

    for name in (
        "format_roman_page",
        "parse_roman_page",
        "join_soft_hyphen_wraps",
        "parse_page_of_line",
        "is_page_of_footer_layout",
        "strip_page_seam_pair",
        "strip_page_seam_boilerplate",
        "normalize_quote_text",
        "strip_punctuation_footnote_superscripts",
        "normalize_quote_text_with_hyphen_wraps",
        "LINEBREAK_HYPHEN_RE",
        "ZERO_WIDTH_TRANS",
    ):
        assert getattr(manuscript_codec, name) is getattr(page_seam, name)

    assert page_seam.parse_page_of_line("Journal (2024) 1:2 Page 3 of 10") == "3"
    assert page_seam.parse_page_of_line("The drug did not work Page 3 of 10") is None
    assert page_seam.is_page_of_footer_layout(
        ["Body", "Page 1 of 2", "Body", "Page 2 of 2"], [1, 3]
    )
    assert not page_seam.is_page_of_footer_layout(["Page 1 of 2", "Body", "Page 2 of 2"], [0, 2])
    stripped = page_seam.strip_page_seam_boilerplate(
        "--- Page 1 ---\nAlpha line.\n--- Page 2 ---\nBeta line.\n"
    )
    assert "Alpha line." in stripped and "Beta line." in stripped and "--- Page" not in stripped
    assert page_seam.strip_punctuation_footnote_superscripts("result.12 p.12 3.14") == (
        "result. p.12 3.14"
    )
    assert page_seam.strip_punctuation_footnote_superscripts("ß:12") == "ß:12"
    assert page_seam.strip_punctuation_footnote_superscripts("ﬁ.1") == "ﬁ.1"
    assert page_seam.normalize_quote_text_with_hyphen_wraps("interven- tion post- War") == (
        "intervention post- war"
    )


def test_boundary_search_is_linear_on_repeating_periodic_haystacks() -> None:
    """Word-boundary quote search stays linear-time on repeating non-boundary and periodic payloads."""
    cases = [
        ("ab" * 15_000, "ab" * 60_000),
        (("aa " * 10_000) + "a", "aa " * 40_000),
        ("a " + ("not a " * 4_000), "not a " * 16_000),
    ]
    for needle, haystack in cases:
        t0 = time.process_time()
        assert quote_appears_in_text(needle, haystack) is False
        elapsed = time.process_time() - t0
        assert elapsed < 2.0, f"Periodic boundary scan took {elapsed:.3f}s"


def test_three_page_edge_strip_preserves_repeated_negation_and_sentence_prose() -> None:
    """Repeated edge negation or sentence-case prose across 3 pages must not strip and allow fabrication."""
    from essay_writer.citations.pdf_folio_extract import strip_repeated_edge_headers_per_page

    neg_pages = [
        "The intervention did not\nimprove survival in cohort A.",
        "The intervention did not\nreduce mortality in cohort B.",
        "The intervention did not\nlower readmissions in cohort C.",
    ]
    cleaned_pages = strip_repeated_edge_headers_per_page(neg_pages)
    stripped = strip_repeated_edge_headers(neg_pages)
    assert stripped.count("The intervention did not") == 3
    idx = SourceGroundingIndex(
        {"S1": "\n".join(neg_pages)},
        edge_stripped_source_texts_by_id={"S1": "\n".join(cleaned_pages)},
    )
    assert idx.contains_quote("S1", "improve survival in cohort A.") is False
    assert (
        idx.contains_quote("S1", "The intervention did not improve survival in cohort A.") is True
    )

    prose_pages = [
        "The authors observed that\ncohort adherence rose in group A.",
        "The authors observed that\ncohort adherence rose in group B.",
        "The authors observed that\ncohort adherence rose in group C.",
    ]
    assert strip_repeated_edge_headers(prose_pages).count("The authors observed that") == 3

    digit_prose_pages = [
        "The authors observed 3 findings\nin cohort A across urban sites.",
        "The authors observed 3 findings\nin cohort B across rural sites.",
        "The authors observed 3 findings\nin cohort C across coastal sites.",
    ]
    assert (
        strip_repeated_edge_headers(digit_prose_pages).count("The authors observed 3 findings") == 3
    )

    colon_prose_pages = [
        "The authors observed that:\ncohort A retention improved.",
        "The authors observed that:\ncohort B retention improved.",
        "The authors observed that:\ncohort C retention improved.",
    ]
    assert strip_repeated_edge_headers(colon_prose_pages).count("The authors observed that:") == 3

    from essay_writer.citations.pdf_grounding_helpers import (
        has_header_footer_structure,
        select_edge_line_indices,
    )

    overlong_third = [
        "DOI: 10.1000/edge.1",
        "Journal of Policy",
        "Long body paragraph " + ("no. 1 " * 60),
        "Middle body line.",
        "Closing body line.",
    ]
    assert 2 not in select_edge_line_indices(overlong_third)
    assert has_header_footer_structure("2024", "#") is True
    assert (
        has_header_footer_structure(
            "The authors observed 3 findings", "the authors observed # findings"
        )
        is False
    )
    assert (
        has_header_footer_structure("The authors observed that:", "the authors observed that:")
        is False
    )

    header_pages = [
        "Journal of Policy, Vol. 12, No. 4\nPage 3\nCohort A outcomes improved.\nDOI: 10.1000/j.2024\n10",
        "Journal of Policy, Vol. 12, No. 4\nPage 4\nCohort B outcomes improved.\nDOI: 10.1000/j.2024\n11",
        "Journal of Policy, Vol. 12, No. 4\nPage 5\nCohort C outcomes improved.\nDOI: 10.1000/j.2024\n12",
    ]
    stripped_headers = strip_repeated_edge_headers(header_pages, printed_pages=("10", "11", "12"))
    assert "Journal of Policy" not in stripped_headers
    assert "Page 4" not in stripped_headers
    assert "DOI: 10.1000/j.2024" not in stripped_headers
    assert "Cohort B outcomes improved." in stripped_headers


def test_expanded_negation_cues_and_false_positive_guards() -> None:
    """Academic negation cues block fabrication while 'no.4' and colon-separated clauses pass."""
    from essay_writer.domain.quote_grounding import gap_excises_negation

    blocked_cases = [
        ("improved recovery rates.", "The drug rarely improved recovery rates."),
        ("reduced hospital readmissions.", "Older patients seldom reduced hospital readmissions."),
        ("improved recovery rates.", "The trials haven't improved recovery rates."),
        ("improved recovery rates.", "The clinic hasn't improved recovery rates."),
        ("improved recovery rates.", "Prior cohorts hadn't improved recovery rates."),
        ("improve recovery rates.", "These protocols fail to improve recovery rates."),
        ("improve retention.", "The intervention fails to improve retention."),
        (
            "the policy improved retention.",
            "There is little evidence that the policy improved retention.",
        ),
        (
            "the policy improved retention.",
            "There is no evidence that the policy improved retention.",
        ),
        (
            "the policy improved retention.",
            "The data contradicts the claim that the policy improved retention.",
        ),
        (
            "the policy improved retention.",
            "Later trials refuted the claim that the policy improved retention.",
        ),
        ("improve recovery.", "The treatment is unlikely to improve recovery."),
    ]
    for quote, src in blocked_cases:
        assert quote_appears_in_text(quote, src) is False, (quote, src)

    assert gap_excises_negation("fails to", "the protocol improves outcomes") is True
    assert gap_excises_negation("little evidence that", "the policy improved retention") is True
    assert gap_excises_negation("haven't consistently", "the trials improved rates") is True

    assert quote_appears_in_text(
        "lease invalidation reduced latency.",
        "In Case no.4, lease invalidation reduced latency.",
    )
    assert quote_appears_in_text(
        "lease invalidation reduced latency.",
        "In Case No. 4, lease invalidation reduced latency.",
    )
    assert quote_appears_in_text(
        "costs rose by 12%.",
        "No savings occurred: costs rose by 12%.",
    )
    assert (
        quote_appears_in_text(
            "improved retention.",
            "The study found no evidence of: improved retention.",
        )
        is False
    )
    assert quote_appears_in_text(
        "recovery improved across clinics.",
        "The failure analysis confirmed that recovery improved across clinics.",
    )
    assert quote_appears_in_text(
        "notable gains across clinics.",
        "The protocol showed notable gains across clinics.",
    )
    assert quote_appears_in_text(
        "improved outcomes across sites.",
        "The study resolved earlier contradictions and improved outcomes across sites.",
    )

    from essay_writer.domain.quote_grounding import contains_negation_cue

    t0 = time.process_time()
    assert contains_negation_cue("no. 1 " * 20_000) is False
    elapsed = time.process_time() - t0
    assert elapsed < 2.0, f"Bibliographic 'no. 1' negation scan took {elapsed:.3f}s"


def test_question_polarity_flip_guards_across_trailing_context_and_omitted_punct() -> None:
    """Quotes inside interrogative sentences must preserve '?' or interrogative framing."""
    assert (
        quote_appears_in_text(
            "lease renewal cut latency.",
            "Does lease renewal cut latency in practice?",
        )
        is False
    )
    assert (
        quote_appears_in_text(
            "Did carbon pricing reduce emissions.",
            "Did carbon pricing reduce emissions ?",
        )
        is False
    )
    assert (
        quote_appears_in_text(
            "carbon pricing reduce emissions",
            "Does carbon pricing reduce emissions?",
        )
        is False
    )
    assert (
        quote_appears_in_text(
            "Did carbon pricing reduce emissions.",
            "Did carbon pricing reduce emissions (2024)?",
        )
        is False
    )
    assert (
        quote_appears_in_text(
            "carbon pricing ... reduce emissions",
            "Does urban carbon pricing reliably reduce emissions in practice?",
        )
        is False
    )

    assert quote_appears_in_text(
        "Does carbon pricing reduce emissions?",
        "Does carbon pricing reduce emissions?",
    )
    assert quote_appears_in_text(
        "Does carbon pricing reduce emissions",
        "Does carbon pricing reduce emissions?",
    )
    assert quote_appears_in_text(
        "Lease renewal cuts latency",
        "Lease renewal cuts latency. Does it also cut costs?",
    )
    assert quote_appears_in_text(
        "The question remains",
        "The question remains: did carbon pricing reduce emissions?",
    )


def test_footnote_superscripts_unicode_percent_lists_and_page_seam_combos() -> None:
    """Unicode superscripts, % footnotes, comma lists, and seam+footnote quotes match safely."""
    from essay_writer.domain.manuscript_codec import (
        quote_crosses_page_seam,
        strip_punctuation_footnote_superscripts,
    )

    assert quote_appears_in_text(
        "The trial improved retention. Next, costs fell.",
        "The trial improved retention.\u00b2 Next, costs fell.",
    )
    assert quote_appears_in_text(
        "dropped by 24% across cohorts",
        "dropped by 24%1 across cohorts",
    )
    assert quote_appears_in_text(
        "dropped by 24% across cohorts",
        "dropped by 24%\u00b9 across cohorts",
    )
    assert quote_appears_in_text(
        "The trial improved retention. Next, costs fell.",
        "The trial improved retention.1,2 Next, costs fell.",
    )
    assert quote_appears_in_text(
        "reported in 2024. Next, costs fell.",
        "reported in 2024.\u00b9 Next, costs fell.",
    )
    assert strip_punctuation_footnote_superscripts("dropped by 24%1 across") == (
        "dropped by 24% across"
    )
    assert strip_punctuation_footnote_superscripts("mean 3.14, 1,000, 10:30, 2\u00b2") == (
        "mean 3.14, 1,000, 10:30, 2\u00b2"
    )

    src_seam_fn = (
        "--- Page 1 ---\nThe trial improved retention.1\n--- Page 2 ---\nNext, costs fell."
    )
    assert quote_appears_in_text("The trial improved retention. Next, costs fell.", src_seam_fn)
    assert SourceGroundingIndex({"S1": src_seam_fn}).contains_quote(
        "S1", "The trial improved retention. Next, costs fell."
    )
    assert quote_crosses_page_seam(
        "The trial improved retention. Next, costs fell.",
        "The trial improved retention.1",
        "Next, costs fell.",
    )


def test_question_polarity_kmp_scan_stays_linear_time() -> None:
    """Periodic question haystacks must not trigger O(N*M) framing rescans per KMP match."""
    from essay_writer.domain.quote_grounding import (
        ends_with_question_polarity_flip,
        preserves_interrogative_framing,
    )

    t0 = time.process_time()
    assert quote_appears_in_text(("a? " * 2_000) + "a", "a? " * 50_000) is False
    ellipsis_src = ("alpha beta " + ("gamma delta? " * 50)) * 80
    ellipsis_quote = "alpha beta ... " + ("gamma delta? " * 20) + "gamma delta"
    assert quote_appears_in_text(ellipsis_quote, ellipsis_src) is False
    elapsed = time.process_time() - t0
    assert elapsed < 2.0, f"Question-polarity KMP/ellipsis scan took {elapsed:.3f}s"

    q_src = "does carbon pricing reduce emissions?"
    assert ends_with_question_polarity_flip(q_src, 36, "carbon pricing reduce emissions") is True
    assert (
        ends_with_question_polarity_flip(q_src, 36, "does carbon pricing reduce emissions") is False
    )
    assert preserves_interrogative_framing("does carbon pricing reduce emissions") is True
    assert preserves_interrogative_framing("carbon pricing reduce emissions") is False
    assert preserves_interrogative_framing("does carbon pricing reduce emissions.") is False


def test_biblio_no_regex_blocks_roman_letter_prose_words() -> None:
    """Only numeric 'no. 4' / 'no.4' bypasses negation; 'No. I' and 'No. ill' stay negated."""
    from essay_writer.domain.quote_grounding import contains_negation_cue

    assert contains_negation_cue("Does this therapy work? No. I observed large gains.") is True
    assert contains_negation_cue("No. ill effects were observed.") is True
    assert (
        quote_appears_in_text(
            "Does this therapy work? ... observed large gains.",
            "Does this therapy work? No. I observed large gains.",
        )
        is False
    )
    assert (
        quote_appears_in_text(
            "The trial reported ... effects were observed.",
            "The trial reported No. ill effects were observed.",
        )
        is False
    )

    assert quote_appears_in_text(
        "lease invalidation reduced latency.",
        "In Case no.4, lease invalidation reduced latency.",
    )
    assert quote_appears_in_text(
        "lease invalidation reduced latency.",
        "In Case No. 4, lease invalidation reduced latency.",
    )
    assert contains_negation_cue("Journal of Policy, Vol. 12, No. 4") is False


def test_negated_framing_clause_before_colon_blocks_but_contrastive_colon_passes() -> None:
    """Negated framing clauses preserve negation across ':'; independent contrastive clauses reset."""
    blocked_colon_cases = [
        (
            "early intervention improved test scores.",
            "We found no evidence for the claim: early intervention improved test scores.",
        ),
        (
            "early intervention improved test scores.",
            "The results did not support the hypothesis: early intervention improved test scores.",
        ),
        (
            "early intervention improved test scores.",
            "The study did not support the hypothesis: early intervention improved test scores.",
        ),
        (
            "early intervention improved test scores.",
            "The hypothesis was not supported: early intervention improved test scores.",
        ),
        (
            "early intervention improved test scores.",
            "No evidence for the claim was found: early intervention improved test scores.",
        ),
        (
            "early intervention improved test scores.",
            "The data contradict the conclusion: early intervention improved test scores.",
        ),
        (
            "early intervention improved test scores.",
            "There is little evidence for the view: early intervention improved test scores.",
        ),
    ]
    for quote, src in blocked_colon_cases:
        assert quote_appears_in_text(quote, src) is False, (quote, src)

    allowed_colon_cases = [
        ("costs rose by 12%.", "No savings occurred: costs rose by 12%."),
        ("costs rose by 12%.", "No treatment reduced the effect: costs rose by 12%."),
        ("costs rose by 12%.", "No patients reported a side effect: costs rose by 12%."),
        ("adherence remained 98%.", "No patients withdrew: adherence remained 98%."),
        ("they rose by 12%.", "Costs did not fall: they rose by 12%."),
        (
            "scores remained flat across sites.",
            "Neither group improved: scores remained flat across sites.",
        ),
        (
            "attendance rose.",
            "We found no evidence for the claim: early intervention improved test scores. "
            "However, attendance rose.",
        ),
    ]
    for quote, src in allowed_colon_cases:
        assert quote_appears_in_text(quote, src) is True, (quote, src)


def test_pdf_bracket_punct_whitespace_and_degree_lookalikes() -> None:
    assert normalize_quote_text("0.15 m3 m\u20133\n), the cooling") == "0.15 m3 m-3), the cooling"
    assert normalize_quote_text("0.3 \u25e6C and 1.2 \u00baC and 2.5 \u02daC") == (
        "0.3 \u00b0c and 1.2 \u00b0c and 2.5 \u00b0c"
    )
    assert normalize_quote_text("( cooling ) [ table 1 ] , ; : ! ?") == "(cooling) [table 1],;:!?"

    assert quote_appears_in_text(
        "0.15 m3 m\u20133), the cooling",
        "At low moisture (0.15 m3 m\u20133\n), the cooling effect stabilized.",
    )
    assert quote_appears_in_text("0.3 \u00b0C", "Mean reduction reached 0.3 \u25e6C at noon.")
    assert quote_appears_in_text("0.3 \u00b0C", "Mean reduction reached 0.3 \u00baC at noon.")
    assert quote_appears_in_text("0.3 \u00b0C", "Mean reduction reached 0.3 \u02daC at noon.")
    assert quote_appears_in_text(
        "(cooling effect)",
        "The measured (\ncooling effect\n) remained consistent.",
    )
    assert quote_appears_in_text(
        "[panel A]",
        "Results for [ panel A ] were stable.",
    )

    assert not quote_appears_in_text(
        "0.15 m3 m\u20133), the heating",
        "At low moisture (0.15 m3 m\u20133\n), the cooling effect stabilized.",
    )
    assert not quote_appears_in_text(
        "the cooling effect stabilized",
        "The cooling effect did not stabilize.",
    )
    assert not quote_appears_in_text(
        "the cooling effect stabilize.",
        "Did the cooling effect stabilize ?",
    )
    assert not quote_appears_in_text(
        "the cooling effect stabilize",
        "Did the cooling effect stabilize ?",
    )
    assert not quote_appears_in_text(
        "0.4 \u00b0C",
        "Mean reduction reached 0.3 \u25e6C at noon.",
    )
