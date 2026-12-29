"""Regression tests for Camp Cite parsing, checking, rendering, and .docx hardening."""

from __future__ import annotations

import time
import zipfile
from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from openxml_audit import OpenXmlValidator

from camp_cite import (
    CitationCluster,
    CitationItem,
    Contributor,
    FieldProvenance,
    PartialDate,
    SecondaryRef,
    SourceCard,
    SourceType,
    TextDraftInput,
    check,
    convert,
    generate,
    get_style,
    read_docx,
)
from camp_cite.styles.apa7 import Apa7Plugin
from camp_cite.styles.harvard_ctr import HarvardCtrPlugin


def _validate_openxml(path: Path) -> None:
    validation = OpenXmlValidator().validate(str(path))
    assert validation.is_valid, [str(err) for err in validation.errors[:5]]


# ---------------------------------------------------------------------------
# 1. Truthful .docx run handling & XML quirks
# ---------------------------------------------------------------------------


def test_docx_last_rendered_page_break_and_no_break_hyphen_convert_and_validate(
    tmp_path: Path,
) -> None:
    src = tmp_path / "page_break_and_nbh.docx"
    out = tmp_path / "page_break_and_nbh_apa.docx"

    doc = Document()
    p = doc.add_paragraph()
    # Run containing Word's <w:lastRenderedPageBreak/> AND <w:noBreakHyphen/> inside pp. 10-14
    r = OxmlElement("w:r")
    r.append(OxmlElement("w:lastRenderedPageBreak"))
    t1 = OxmlElement("w:t")
    t1.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    t1.text = "Evidence confirms gains (Smith and Jones, 2023, pp. 10"
    r.append(t1)
    r.append(OxmlElement("w:noBreakHyphen"))
    t2 = OxmlElement("w:t")
    t2.text = "14)."
    r.append(t2)
    p._p.append(r)

    doc.add_heading("References", level=1)
    ref_p = doc.add_paragraph()
    ref_p.add_run("Smith, A. and Jones, B. (2023) 'Urban transit', ")
    it = ref_p.add_run("Transport Policy")
    it.italic = True
    ref_p.add_run(", 12(1), pp. 10")
    nbh_r = OxmlElement("w:r")
    nbh_r.append(OxmlElement("w:noBreakHyphen"))
    ref_p._p.append(nbh_r)
    ref_p.add_run("14.")
    doc.save(str(src))

    snap = read_docx(src)
    assert "pp. 10-14" in snap.body_paragraphs[0].text
    assert "pp. 1014" not in snap.body_paragraphs[0].text
    assert "pp. 10-14" in snap.reference_paragraphs[0].text

    report = convert(src, target_style="apa7", source_style="harvard_ctr", output_docx=out)
    assert report.verdict == "ready", report.issues
    assert report.citations_converted == 1
    assert report.citations_unchanged_for_review == 0
    _validate_openxml(out)

    out_snap = read_docx(out)
    assert "(Smith & Jones, 2023, pp. 10\u201314)" in out_snap.body_paragraphs[0].text
    with zipfile.ZipFile(out, "r") as zf:
        xml_text = zf.read("word/document.xml").decode("utf-8")
    assert "lastRenderedPageBreak" in xml_text


def test_docx_skipped_complex_run_never_reports_false_ready(tmp_path: Path) -> None:
    src = tmp_path / "complex_run.docx"
    out = tmp_path / "complex_run_apa.docx"

    doc = Document()
    # Paragraph 1: normal convertible citation
    doc.add_paragraph("Normal citation works (Smith and Jones, 2023).")
    # Paragraph 2: citation inside a run with an unsupported complex child (<w:sym/>)
    p2 = doc.add_paragraph()
    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = "Complex run citation (Smith and Jones, 2023)."
    r.append(t)
    sym = OxmlElement("w:sym")
    sym.set(qn("w:font"), "Wingdings")
    sym.set(qn("w:char"), "F04A")
    r.append(sym)
    p2._p.append(r)

    doc.add_heading("References", level=1)
    ref_p = doc.add_paragraph()
    ref_p.add_run("Smith, A. and Jones, B. (2023) 'Urban transit', ")
    ref_p.add_run("Transport Policy").italic = True
    ref_p.add_run(", 12(1), pp. 1-10.")
    doc.save(str(src))

    report = convert(src, target_style="apa7", source_style="harvard_ctr", output_docx=out)
    assert report.verdict == "needs_input"
    assert report.citations_converted == 1
    assert report.citations_unchanged_for_review == 1
    assert "docx-span-skipped" in {i.code for i in report.issues}
    assert any("Body paragraph 2" in item for item in report.before_you_submit)

    out_snap = read_docx(out)
    assert "(Smith & Jones, 2023)" in out_snap.body_paragraphs[0].text
    assert "(Smith and Jones, 2023)" in out_snap.body_paragraphs[1].text


def test_docx_shift_enter_br_in_references_check_and_convert(tmp_path: Path) -> None:
    src = tmp_path / "br_refs.docx"
    out = tmp_path / "br_refs_apa.docx"

    doc = Document()
    doc.add_paragraph("Both studies agree (Brown, 2021; Smith and Jones, 2023).")
    doc.add_heading("References", level=1)

    # Single paragraph with two complete Harvard references separated by Shift+Enter (<w:br/>)
    ref_p = doc.add_paragraph()
    ref_p.add_run("Brown, C. (2021) ")
    ref_p.add_run("Cities and transit").italic = True
    ref_p.add_run(". Penguin.")
    br_r = OxmlElement("w:r")
    br_r.append(OxmlElement("w:br"))
    ref_p._p.append(br_r)
    ref_p.add_run("Smith, A. and Jones, B. (2023) 'Urban policy', ")
    ref_p.add_run("Transport Policy").italic = True
    ref_p.add_run(", 12(1), pp. 1\u201310.")
    doc.save(str(src))

    snap = read_docx(src)
    assert len(snap.reference_paragraphs) == 2
    assert any(r.italic for r in snap.reference_paragraphs[0].runs)
    assert any(r.italic for r in snap.reference_paragraphs[1].runs)

    chk = check(src, style_id="harvard_ctr")
    assert chk.verdict == "ready", chk.issues
    assert chk.coverage.references_scanned == 2

    conv = convert(src, target_style="apa7", source_style="harvard_ctr", output_docx=out)
    assert conv.verdict == "ready", conv.issues
    assert conv.references_converted == 2
    _validate_openxml(out)

    out_chk = check(out, style_id="apa7")
    assert out_chk.verdict == "ready", out_chk.issues

    # A single reference with a soft <w:br/> before 'Available at:' stays ONE reference
    soft_wrap = tmp_path / "br_soft_wrap.docx"
    wdoc = Document()
    wdoc.add_paragraph("Single online source (Smith, 2023).")
    wdoc.add_heading("References", level=1)
    rp = wdoc.add_paragraph()
    rp.add_run("Smith, A. (2023) ")
    rp.add_run("Online report").italic = True
    rp.add_run(".")
    br2 = OxmlElement("w:r")
    br2.append(OxmlElement("w:br"))
    rp._p.append(br2)
    rp.add_run("Available at: https://example.org/report (Accessed: 14 May 2024).")
    wdoc.save(str(soft_wrap))
    wsnap = read_docx(soft_wrap)
    assert len(wsnap.reference_paragraphs) == 1
    assert check(soft_wrap, style_id="harvard_ctr").verdict == "ready"


def test_docx_convert_removes_blank_ref_spacers_and_clears_page_break_before(
    tmp_path: Path,
) -> None:
    src = tmp_path / "apa_spacers.docx"
    out = tmp_path / "harvard_clean.docx"

    doc = Document()
    doc.add_paragraph("Evidence shows progress (Smith & Jones, 2023; Taylor, 2022).")
    h = doc.add_heading("References", level=1)
    h.paragraph_format.page_break_before = True

    doc.add_paragraph("")  # Blank spacer after heading
    p1 = doc.add_paragraph()
    p1.add_run("Smith, A., & Jones, B. (2023). Urban policy. ")
    p1.add_run("Transport Policy").italic = True
    p1.add_run(", ")
    p1.add_run("12").italic = True
    p1.add_run("(1), 1\u201310.")
    doc.add_paragraph("   ")  # Blank spacer between references
    p2 = doc.add_paragraph()
    p2.add_run("Taylor, R. (2022). Rail systems. ")
    p2.add_run("Journal of Mobility").italic = True
    p2.add_run(", ")
    p2.add_run("4").italic = True
    p2.add_run("(2), 20\u201330.")
    doc.add_paragraph("")  # Trailing blank spacer before appendix
    doc.add_paragraph("Appendix A: Notes")
    doc.add_paragraph("Appendix content stays intact.")
    doc.save(str(src))

    conv = convert(src, target_style="harvard_ctr", source_style="apa7", output_docx=out)
    assert conv.verdict == "ready", conv.issues
    _validate_openxml(out)

    out_doc = Document(str(out))
    paras = list(out_doc.paragraphs)
    ref_heading_idx = next(i for i, p in enumerate(paras) if p.text.strip() == "References")
    app_idx = next(i for i, p in enumerate(paras) if p.text.strip() == "Appendix A: Notes")

    assert paras[ref_heading_idx].paragraph_format.page_break_before is False
    between = paras[ref_heading_idx + 1 : app_idx]
    assert len(between) == 2
    assert all(p.text.strip() for p in between)
    assert paras[app_idx + 1].text.strip() == "Appendix content stays intact."


# ---------------------------------------------------------------------------
# 2. Bare-DOI generate() source_type update
# ---------------------------------------------------------------------------


class _TypedDoiResolver:
    def resolve_doi(self, doi: str) -> SourceCard | None:
        if doi == "10.1000/book.1":
            return SourceCard(
                source_id="r-book",
                source_type=SourceType.BOOK,
                authors=(Contributor(family="Clark", given="Elena"),),
                published_date=PartialDate(year=2021),
                title="Foundations of Policy",
                publisher="Routledge",
                publisher_place="London",
                doi=doi,
                field_provenance={"source_type": FieldProvenance.CROSSREF},
            )
        if doi == "10.1000/report.1":
            return SourceCard(
                source_id="r-rep",
                source_type=SourceType.REPORT,
                authors=(Contributor(literal="World Health Organization", is_organisation=True),),
                published_date=PartialDate(year=2023),
                title="Global Air Quality",
                report_number="Report 42",
                publisher="World Health Organization",
                doi=doi,
                field_provenance={"source_type": FieldProvenance.CROSSREF},
            )
        return None

    def resolve_query(
        self, *, title: str = "", author: str = "", year: int | None = None
    ) -> tuple[SourceCard, ...]:
        del title, author, year
        return ()


def test_generate_bare_doi_updates_source_type_from_resolver() -> None:
    res = generate(
        ("10.1000/book.1", "10.1000/report.1"),
        style_id="apa7",
        resolver=_TypedDoiResolver(),
    )
    assert res.used_online_lookup is True
    assert not res.before_you_submit
    texts = {c.source_id: c.reference.text for c in res.citations}
    assert "Routledge" in texts["S1"]
    assert any(
        r.italic and "Foundations of policy" in r.text for r in res.citations[0].reference.runs
    )
    assert "Report 42" in texts["S2"]


# ---------------------------------------------------------------------------
# 3. check() regex bug: case-sensitive abbreviation group
# ---------------------------------------------------------------------------


def test_check_does_not_steal_parenthetical_citations_after_capitalized_words() -> None:
    draft = TextDraftInput(
        body=(
            "Adoption in London (Smith, 2020) and across Europe (Jones, 2021) rose. "
            "Health guidance in London (WHO, 2022) also changed."
        ),
        references=(
            "Jones, B. (2021). European trends. Policy Review, 5(1), 1\u201310.\n"
            "Smith, A. (2020). Urban adoption. Urban Studies, 12(2), 20\u201330.\n"
            "World Health Organization. (2022). Urban health guide. WHO Press."
        ),
    )
    rep = check(draft, style_id="apa7")
    assert rep.verdict == "ready", rep.issues


# ---------------------------------------------------------------------------
# 4. Narrative author scanning: possessives, adverbs, org connectors, NBSP
# ---------------------------------------------------------------------------


def test_narrative_possessives_in_check_and_convert() -> None:
    harvard_draft = TextDraftInput(
        body=(
            "Smith's (2020) model holds. "
            "Brown and Lee\u2019s (2022) data agree. "
            "Jones' (2021) findings stand. "
            "Clark, Adams and Patel's (2019) study confirmed this."
        ),
        references=(
            "Brown, K. and Lee, M. (2022) 'Transit data', Transport Studies, 10(1), pp. 1\u201310.\n"
            "Clark, E., Adams, R. and Patel, D. (2019) 'Rail study', Rail Review, 4(2), pp. 5\u201315.\n"
            "Jones, B. (2021) 'Urban findings', Urban Policy, 7(1), pp. 10\u201320.\n"
            "Smith, A. (2020) 'Core model', Policy Studies, 3(1), pp. 1\u20138."
        ),
    )
    chk = check(harvard_draft, style_id="harvard_ctr")
    assert chk.verdict == "ready", chk.issues

    conv = convert(harvard_draft, target_style="apa7", source_style="harvard_ctr")
    assert conv.verdict == "ready", conv.issues
    assert conv.prose_words_changed == 0
    assert "Smith's (2020) model holds." in conv.converted_text
    assert "Brown and Lee\u2019s (2022) data agree." in conv.converted_text
    assert "Jones' (2021) findings stand." in conv.converted_text
    assert "Clark et al.'s (2019) study confirmed this." in conv.converted_text


def test_narrative_discourse_markers_and_comma_adverbs() -> None:
    harvard_draft = TextDraftInput(
        body=(
            "However, Smith (2020) argues this. "
            "Moreover, Brown (2022) agrees. "
            "Furthermore, Smith and Jones (2023) confirm it. "
            "Both Clark, Adams and Patel (2019) concur. "
            "Furthermore, World Health Organization (WHO, 2023) noted gains. "
            "According to Smith (2020), results hold."
        ),
        references=(
            "Brown, K. (2022) 'Transit data', Transport Studies, 10(1), pp. 1\u201310.\n"
            "Clark, E., Adams, R. and Patel, D. (2019) 'Rail study', Rail Review, 4(2), pp. 5\u201315.\n"
            "Smith, A. (2020) 'Core model', Policy Studies, 3(1), pp. 1\u20138.\n"
            "Smith, A. and Jones, B. (2023) 'Joint study', Policy Review, 8(1), pp. 12\u201320.\n"
            "World Health Organization (2023) 'Global report', Public Health, 15(1), pp. 1\u20139."
        ),
    )
    chk = check(harvard_draft, style_id="harvard_ctr")
    assert chk.verdict == "ready", chk.issues

    conv = convert(harvard_draft, target_style="apa7", source_style="harvard_ctr")
    assert conv.verdict == "ready", conv.issues
    assert conv.prose_words_changed == 0
    assert "However, Smith (2020) argues this." in conv.converted_text
    assert "Moreover, Brown (2022) agrees." in conv.converted_text
    assert "Furthermore, Smith and Jones (2023) confirm it." in conv.converted_text
    assert "Both Clark et al. (2019) concur." in conv.converted_text
    assert "Furthermore, World Health Organization (2023) noted gains." in conv.converted_text
    assert "According to Smith (2020), results hold." in conv.converted_text


def test_narrative_organisations_with_lowercase_connectors() -> None:
    draft = TextDraftInput(
        body=(
            "Data from the Office for National Statistics (ONS, 2020) confirm trends. "
            "The Bank of England (2021) updated forecasts. "
            "The Department of Health and Social Care (2022) issued guidance. "
            "Support for Smith (2020) remains strong."
        ),
        references=(
            "Bank of England. (2021). Monetary policy report. Bank of England.\n"
            "Department of Health and Social Care. (2022). Care guidance. UK Government.\n"
            "Office for National Statistics. (2020). Labour market overview. ONS.\n"
            "Smith, A. (2020). Core model. Policy Studies, 3(1), 1\u20138."
        ),
    )
    chk = check(draft, style_id="apa7")
    assert chk.verdict == "ready", chk.issues

    apa = Apa7Plugin()
    cands = apa.parse_citations(draft.body)
    authors = [c.extra["parsed_items"][0]["author_text"] for c in cands]
    assert authors == [
        "Office for National Statistics",
        "Bank of England",
        "Department of Health and Social Care",
        "Smith",
    ]


def test_narrative_nbsp_in_check_and_convert() -> None:
    harvard_draft = TextDraftInput(
        body="Smith\u00a0et\u00a0al.\u00a0(2021) hold.",
        references=(
            "Smith, A., Jones, B., Brown, C. and Lee, D. (2021) 'Multi study', "
            "Policy Review, 10(1), pp. 1\u201312."
        ),
    )
    chk = check(harvard_draft, style_id="harvard_ctr")
    assert chk.verdict == "ready", chk.issues

    conv = convert(harvard_draft, target_style="apa7", source_style="harvard_ctr")
    assert conv.verdict == "ready", conv.issues
    assert conv.citations_converted == 1
    assert "Smith et al. (2021) hold." in conv.converted_text


# ---------------------------------------------------------------------------
# 5. check() false positives & convert() auto-detection / ellipsis honesty
# ---------------------------------------------------------------------------


def test_check_apa7_collapsed_years_disambiguated_undated_inpress_and_original_date() -> None:
    draft = TextDraftInput(
        body=(
            "Multiple works agree (Lee, 2022a, 2022b; Smith, 2020, 2021). "
            "Undated guidance (World Health Organization [WHO], n.d.-a, n.d.-b), "
            "forthcoming research (Patel, in press-a), and classic theory (Freud, 1900/2010) concur."
        ),
        references=(
            "Freud, S. (2010). The interpretation of dreams. Basic Books. (Original work published 1900)\n"
            "Lee, M. (2022a). First study. Journal of Policy, 1(1), 1\u201310.\n"
            "Lee, M. (2022b). Second study. Journal of Policy, 1(2), 11\u201320.\n"
            "Patel, D. (in press-a). Upcoming findings. Nature.\n"
            "Smith, A. (2020). Earlier work. Urban Studies, 5(1), 1\u20138.\n"
            "Smith, A. (2021). Later work. Urban Studies, 6(1), 1\u20139.\n"
            "World Health Organization. (n.d.-a). Air guidance. WHO.\n"
            "World Health Organization. (n.d.-b). Water guidance. WHO."
        ),
    )
    rep = check(draft, style_id="apa7")
    assert rep.verdict == "ready", rep.issues

    harvard_disambig = TextDraftInput(
        body="Undated and forthcoming Harvard works agree (Adams, no date a; Adams, no date b; Patel, in press a).",
        references=(
            "Adams, C. (no date a) First undated note. Penguin.\n"
            "Adams, C. (no date b) Second undated note. Penguin.\n"
            "Patel, D. (in press a) 'Upcoming findings', Nature (in press a)."
        ),
    )
    h_rep = check(harvard_disambig, style_id="harvard_ctr")
    assert h_rep.verdict == "ready", h_rep.issues


def test_check_apa7_lead_initials_and_818_collision_expansion() -> None:
    draft = TextDraftInput(
        body=(
            "Distinct lead authors differ (A. Smith, 2020; B. Smith, 2020). "
            "Colliding teams expand cleanly (Clark, Jones, & Brown, 2020; Clark, Jones, & Lee, 2020)."
        ),
        references=(
            "Clark, E., Jones, B., & Brown, C. (2020). Study one. Nature, 10(1), 1\u20135.\n"
            "Clark, E., Jones, B., & Lee, D. (2020). Study two. Nature, 10(2), 6\u201310.\n"
            "Smith, A. (2020). First perspective. Policy Review, 4(1), 1\u20139.\n"
            "Smith, B. (2020). Second perspective. Policy Review, 4(2), 10\u201318."
        ),
    )
    rep = check(draft, style_id="apa7")
    assert rep.verdict == "ready", rep.issues


def test_check_alphabetical_order_matches_style_plugins_for_ampersands_and_particles() -> None:
    cards = (
        SourceCard(
            source_id="s1",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="De Vries", given="Pieter"),),
            published_date=PartialDate(year=2021),
            title="Dutch study",
            container_title="Policy Review",
            volume="10",
            pages="1-10",
        ),
        SourceCard(
            source_id="s2",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="van der Berg", given="Jan"),),
            published_date=PartialDate(year=2020),
            title="Particle study",
            container_title="Policy Review",
            volume="9",
            pages="1-8",
        ),
        SourceCard(
            source_id="s3",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Smith", given="Ada"),
                Contributor(family="Brown", given="Clara"),
                Contributor(family="Davis", given="Dan"),
            ),
            published_date=PartialDate(year=2020),
            title="Three author study",
            container_title="Nature",
            volume="50",
            pages="1-5",
        ),
        SourceCard(
            source_id="s4",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Smith", given="Ada"),
                Contributor(family="Lee", given="Mei"),
            ),
            published_date=PartialDate(year=2020),
            title="Two author study",
            container_title="Nature",
            volume="51",
            pages="6-10",
        ),
    )

    apa_gen = generate(cards, style_id="apa7")
    apa_draft = TextDraftInput(
        body="Works agree (De Vries, 2021; Smith et al., 2020; Smith & Lee, 2020; van der Berg, 2020).",
        references="\n".join(e.text for e in apa_gen.entries),
    )
    apa_chk = check(apa_draft, style_id="apa7")
    assert "ref-alphabetical-order" not in {i.code for i in apa_chk.issues}

    h_gen = generate(cards, style_id="harvard_ctr")
    h_draft = TextDraftInput(
        body="Works agree (van der Berg, 2020; De Vries, 2021; Smith and Lee, 2020; Smith, Brown and Davis, 2020).",
        references="\n".join(e.text for e in h_gen.entries),
    )
    h_chk = check(h_draft, style_id="harvard_ctr")
    assert "ref-alphabetical-order" not in {i.code for i in h_chk.issues}


def test_organisations_with_ampersand_and_and_in_check_and_auto_convert() -> None:
    apa_draft = TextDraftInput(
        body=(
            "Guidance from (Centers for Disease Control and Prevention, 2022) and "
            "(Procter & Gamble, 2021) and "
            "(World Health Organization, Department of Health and Ageing, 2020) aligns. "
            "Procter & Gamble (2021) reported growth."
        ),
        references=(
            "Centers for Disease Control and Prevention. (2022). Health trends. CDC.\n"
            "Procter & Gamble. (2021). Annual sustainability report. Procter & Gamble.\n"
            "World Health Organization, Department of Health and Ageing. (2020). Ageing policy. WHO."
        ),
    )
    apa_chk = check(apa_draft, style_id="apa7")
    assert apa_chk.verdict == "ready", apa_chk.issues

    # Auto-detect APA -> Harvard CTR must NOT refuse as mixed-source-style
    conv_h = convert(apa_draft, target_style="harvard_ctr", source_style="auto")
    assert conv_h.verdict != "refused", conv_h.issues
    assert conv_h.source_style_id == "apa7"

    harvard_draft = TextDraftInput(
        body=(
            "Corporate reports (Procter & Gamble, 2021) and public guidance "
            "(Centers for Disease Control and Prevention, 2022) agree."
        ),
        references=(
            "Centers for Disease Control and Prevention (2022) Health trends. CDC.\n"
            "Procter & Gamble (2021) Annual sustainability report. Procter & Gamble."
        ),
    )
    h_chk = check(harvard_draft, style_id="harvard_ctr")
    assert h_chk.verdict == "ready", h_chk.issues

    conv_a = convert(harvard_draft, target_style="apa7", source_style="auto")
    assert conv_a.verdict == "ready", conv_a.issues
    assert conv_a.source_style_id == "harvard_ctr"


def test_check_skips_quoted_citations() -> None:
    draft = TextDraftInput(
        body=(
            'The witness wrote "previous studies (Ghost, 1999) disagree" and '
            "\u201calso (Phantom & Shade, 1998)\u201d while real text cites (Smith, 2020)."
        ),
        references="Smith, A. (2020) 'Real study', Policy Review, 10(1), pp. 1\u20135.",
    )
    rep = check(draft, style_id="harvard_ctr")
    assert rep.verdict == "ready", rep.issues


def test_apa7_21_plus_author_ellipsis_check_and_convert_honesty() -> None:
    surnames = (
        "Adams",
        "Baker",
        "Clark",
        "Davis",
        "Evans",
        "Foster",
        "Green",
        "Harris",
        "Irwin",
        "Jones",
        "Khan",
        "Lewis",
        "Miller",
        "Nelson",
        "Owen",
        "Patel",
        "Quinn",
        "Roberts",
        "Smith",
    )
    first_19 = ", ".join(f"{name}, A." for name in surnames)
    for ellipsis in ("...", ". . ."):
        apa_draft = TextDraftInput(
            body="Large consortium work confirmed this (Adams et al., 2024).",
            references=(
                f"{first_19}, {ellipsis} Young, U. (2024). Consortium findings. "
                "Nature, 620(1), 1\u201315. https://doi.org/10.1038/consortium"
            ),
        )
        chk = check(apa_draft, style_id="apa7")
        assert chk.verdict == "ready", (ellipsis, chk.issues)

        conv = convert(apa_draft, target_style="harvard_ctr", source_style="apa7")
        assert conv.verdict == "needs_input"
        assert "elided-author-list" in {i.code for i in conv.issues}
        assert any("elides middle authors" in note for note in conv.before_you_submit)
        assert "... and Young" not in conv.converted_text
        assert "and Young, U. et al." not in conv.converted_text
        assert "Adams, A. (2024)" in conv.converted_text

    # Also verify alphanumeric synthetic author names like Author1..Author21 work cleanly
    syn_19 = ", ".join(f"Author{i}, A." for i in range(1, 20))
    syn_draft = TextDraftInput(
        body="Consortium study agrees (Author1 et al., 2024).",
        references=(
            f"{syn_19}, . . . Author21, U. (2024). Consortium findings. Nature, 620(1), 1\u201315."
        ),
    )
    assert check(syn_draft, style_id="apa7").verdict == "ready"


# ---------------------------------------------------------------------------
# 6. Roman folio locators & suffix commas
# ---------------------------------------------------------------------------


def test_roman_folio_locators_and_chapter_pages_round_trip() -> None:
    harvard_draft = TextDraftInput(
        body="Preface details appear early (Smith, 2020, p. iv) and continue (Smith, 2020, pp. xi-xiii).",
        references=(
            "Smith, A. (2020) 'Preface essay', in C. Brown (ed.) Handbook of Ethics. "
            "London: Routledge, pp. xi-xiii."
        ),
    )
    to_apa = convert(harvard_draft, target_style="apa7", source_style="harvard_ctr")
    assert to_apa.verdict == "ready", to_apa.issues
    assert "(Smith, 2020, p. iv)" in to_apa.converted_text
    assert "(Smith, 2020, pp. xi\u2013xiii)" in to_apa.converted_text
    assert "(pp. xi\u2013xiii)" in to_apa.converted_text

    back_h = convert(to_apa.converted_text, target_style="harvard_ctr", source_style="apa7")
    assert "(Smith, 2020, p. iv)" in back_h.converted_text
    assert "pp. xi\u2013xiii" in back_h.converted_text


def test_citation_suffix_joins_with_comma_without_double_punctuation() -> None:
    card = SourceCard(
        source_id="s1",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Smith", given="Ada"),),
        published_date=PartialDate(year=2020),
        title="Ethics",
        publisher="Routledge",
        publisher_place="London",
    )
    for plugin in (Apa7Plugin(), HarvardCtrPlugin()):
        plan = plugin.plan_document((card,))
        c_plain = CitationCluster(
            occurrence_id="c1",
            form="parenthetical",
            items=(CitationItem(source_id="s1", suffix="emphasis added"),),
        )
        assert plugin.render_cluster(c_plain, plan).inline_text == "(Smith, 2020, emphasis added)"

        c_narr = CitationCluster(
            occurrence_id="c2",
            form="narrative",
            items=(CitationItem(source_id="s1", suffix="emphasis added"),),
        )
        assert plugin.render_cluster(c_narr, plan).inline_text == "Smith (2020, emphasis added)"

        c_comma = CitationCluster(
            occurrence_id="c3",
            form="parenthetical",
            items=(CitationItem(source_id="s1", suffix=", emphasis added"),),
        )
        assert plugin.render_cluster(c_comma, plan).inline_text == "(Smith, 2020, emphasis added)"

        c_semi = CitationCluster(
            occurrence_id="c4",
            form="parenthetical",
            items=(CitationItem(source_id="s1", suffix="; cf. Table 1"),),
        )
        assert plugin.render_cluster(c_semi, plan).inline_text == "(Smith, 2020; cf. Table 1)"


# ---------------------------------------------------------------------------
# 7. Harvard CTR secondary citations, edited books, plural possessives, anon refs
# ---------------------------------------------------------------------------


def test_harvard_secondary_without_year_and_narrative_secondary() -> None:
    plugin = HarvardCtrPlugin()
    card = SourceCard(
        source_id="s1",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Smith", given="Ada"),),
        published_date=PartialDate(year=2020),
        title="Analysis",
        publisher="Routledge",
        publisher_place="London",
    )
    plan = plugin.plan_document((card,))

    c_no_yr_narr = CitationCluster(
        occurrence_id="c1",
        form="narrative",
        items=(CitationItem(source_id="s1", secondary_of=SecondaryRef(author="Freud")),),
    )
    assert (
        plugin.render_cluster(c_no_yr_narr, plan).inline_text
        == "Freud (no date, cited in Smith, 2020)"
    )

    c_yr_narr = CitationCluster(
        occurrence_id="c2",
        form="narrative",
        items=(
            CitationItem(source_id="s1", secondary_of=SecondaryRef(author="Freud", year="1900")),
        ),
    )
    assert (
        plugin.render_cluster(c_yr_narr, plan).inline_text == "Freud (1900, cited in Smith, 2020)"
    )

    c_no_yr_paren = CitationCluster(
        occurrence_id="c3",
        form="parenthetical",
        items=(CitationItem(source_id="s1", secondary_of=SecondaryRef(author="Freud")),),
    )
    assert (
        plugin.render_cluster(c_no_yr_paren, plan).inline_text
        == "(Freud, no date, cited in Smith, 2020)"
    )

    apa_draft = TextDraftInput(
        body=(
            "Freud (as cited in Smith, 2020) argued this. "
            "Freud (1900, as cited in Smith, 2020) expanded on it."
        ),
        references="Smith, A. (2020). Analysis. Journal of Mind, 4(1), 1\u201310.",
    )
    conv = convert(apa_draft, target_style="harvard_ctr", source_style="apa7")
    assert conv.verdict == "ready", conv.issues
    assert "Freud (no date, cited in Smith, 2020) argued this." in conv.converted_text
    assert "Freud (1900, cited in Smith, 2020) expanded on it." in conv.converted_text


def test_harvard_edited_standalone_books_single_and_multi_editor() -> None:
    multi_ed = SourceCard(
        source_id="ed2",
        source_type=SourceType.BOOK,
        editors=(
            Contributor(family="King", given="Laura", role="editor"),
            Contributor(family="Scott", given="Mark", role="editor"),
        ),
        published_date=PartialDate(year=2021),
        title="Essays on ethics",
        publisher_place="London",
        publisher="Routledge",
    )
    single_ed = SourceCard(
        source_id="ed1",
        source_type=SourceType.BOOK,
        editors=(Contributor(family="Adams", given="Claire", role="editor"),),
        published_date=PartialDate(year=2020),
        title="Single edited volume",
        publisher_place="Oxford",
        publisher="Oxford University Press",
    )
    gen = generate((multi_ed, single_ed), style_id="harvard_ctr")
    assert [c.source_id for c in gen.citations] == ["ed1", "ed2"]
    assert gen.citations[0].parenthetical == "(Adams, 2020)"
    assert gen.citations[0].reference.text == (
        "Adams, C. (ed.) (2020) Single edited volume. Oxford University Press."
    )
    assert gen.citations[1].parenthetical == "(King and Scott, 2021)"
    assert gen.citations[1].reference.text == (
        "King, L. and Scott, M. (eds) (2021) Essays on ethics. Routledge."
    )


def test_harvard_plural_possessive_in_single_quoted_article_title() -> None:
    plugin = HarvardCtrPlugin()
    line = (
        "Smith, A. (2023) 'Teachers' perspectives on AI', "
        "British Journal of Education, 5(1), pp. 12-24."
    )
    parsed = plugin.parse_references([line])
    assert len(parsed) == 1
    card = parsed[0].card
    assert card is not None
    assert card.source_type == SourceType.JOURNAL_ARTICLE
    assert card.title == "Teachers' perspectives on AI"
    assert card.container_title == "British Journal of Education"
    assert card.volume == "5"
    assert card.issue == "1"
    assert card.pages == "12-24"


def test_harvard_anonymous_title_first_reference() -> None:
    plugin = HarvardCtrPlugin()
    line = "Essays on ethics (2021). Cambridge: Cambridge University Press."
    parsed = plugin.parse_references([line])
    assert len(parsed) == 1
    card = parsed[0].card
    assert card is not None
    assert card.source_type == SourceType.BOOK
    assert card.authors == ()
    assert card.title == "Essays on ethics"
    assert card.publisher_place == "Cambridge"
    assert card.publisher == "Cambridge University Press"

    leading_the = "The Oxford companion to ethics (2021). Oxford: Oxford University Press."
    parsed_the = plugin.parse_references([leading_the])
    assert parsed_the[0].card is not None
    assert parsed_the[0].card.source_type == SourceType.BOOK
    assert parsed_the[0].card.authors == ()
    assert parsed_the[0].card.title == "The Oxford companion to ethics"
    assert parsed_the[0].card.publisher_place == "Oxford"
    assert parsed_the[0].card.publisher == "Oxford University Press"


# ---------------------------------------------------------------------------
# 8. APA 7th reference parser fixes
# ---------------------------------------------------------------------------


def test_apa7_title_with_question_or_exclamation_and_subtitle() -> None:
    plugin = Apa7Plugin()
    lines = [
        "Smith, A. (2021). What is AI? A survey. Nature, 10(1), 1\u201310.",
        "Jones, B. (2022). Stop! Look closer. Science, 5(2), 10\u201315.",
        "Brown, C. (2020). What is AI? Nature, 9(1), 1\u20135.",
        "Lee, D. (2021). What is AI? In E. Editor (Ed.), Handbook (pp. 1\u201310). Routledge.",
    ]
    parsed = plugin.parse_references(lines)

    c0 = parsed[0].card
    assert c0 is not None
    assert c0.source_type == SourceType.JOURNAL_ARTICLE
    assert c0.title == "What is AI? A survey"
    assert c0.container_title == "Nature"
    assert c0.volume == "10" and c0.issue == "1" and c0.pages == "1-10"

    c1 = parsed[1].card
    assert c1 is not None
    assert c1.source_type == SourceType.JOURNAL_ARTICLE
    assert c1.title == "Stop! Look closer"
    assert c1.container_title == "Science"

    c2 = parsed[2].card
    assert c2 is not None
    assert c2.source_type == SourceType.JOURNAL_ARTICLE
    assert c2.title == "What is AI?"
    assert c2.container_title == "Nature"

    c3 = parsed[3].card
    assert c3 is not None
    assert c3.source_type == SourceType.BOOK_CHAPTER
    assert c3.title == "What is AI?"
    assert c3.container_title == "Handbook"
    assert c3.publisher == "Routledge"


def test_apa7_journal_title_with_commas() -> None:
    plugin = Apa7Plugin()
    line = "Smith, A. (2020). Article title. Brain, Behavior, and Immunity, 10(1), 1\u20135."
    parsed = plugin.parse_references([line])
    card = parsed[0].card
    assert card is not None
    assert card.source_type == SourceType.JOURNAL_ARTICLE
    assert card.container_title == "Brain, Behavior, and Immunity"
    assert card.volume == "10"
    assert card.issue == "1"
    assert card.pages == "1-5"


def test_apa7_newspaper_full_date_with_numeric_page() -> None:
    plugin = Apa7Plugin()
    line = (
        "Walker, L. (2024, May 14). Rail fares rise again. The Guardian, 12. "
        "https://www.theguardian.com/uk/rail"
    )
    parsed = plugin.parse_references([line])
    card = parsed[0].card
    assert card is not None
    assert card.source_type == SourceType.NEWS_ARTICLE
    assert card.container_title == "The Guardian"
    assert card.pages == "12"
    assert card.volume == ""
    assert card.published_date is not None
    assert (card.published_date.year, card.published_date.month, card.published_date.day) == (
        2024,
        5,
        14,
    )
    assert card.url == "https://www.theguardian.com/uk/rail"


def test_apa7_in_press_journal_article_without_volume_or_issue() -> None:
    plugin = Apa7Plugin()
    lines = [
        "Smith, A. (in press). Forthcoming clinical findings. The Lancet.",
        "Smith, A. (in press-a). Forthcoming clinical findings. The Lancet.",
    ]
    parsed = plugin.parse_references(lines)
    for cand in parsed:
        assert cand.card is not None
        assert cand.card.source_type == SourceType.JOURNAL_ARTICLE
        assert cand.card.container_title == "The Lancet"
        assert cand.card.published_date is not None
        assert cand.card.published_date.status == "in_press"

    apa_draft = TextDraftInput(
        body="Upcoming clinical evidence supports this (Smith, in press).",
        references="Smith, A. (in press). Forthcoming clinical findings. The Lancet.",
    )
    conv = convert(apa_draft, target_style="harvard_ctr", source_style="apa7")
    assert conv.verdict == "needs_input", conv.issues
    assert "missing-target-field" in {i.code for i in conv.issues}
    assert "'Forthcoming clinical findings', The Lancet (in press)." in conv.converted_text


def test_linear_time_adversarial_inputs_no_redos() -> None:
    apa = get_style("apa7")
    harvard = get_style("harvard_ctr")
    assert isinstance(apa, Apa7Plugin)
    assert isinstance(harvard, HarvardCtrPlugin)

    long_commas = "Smith, A. (2020). Title. " + ", ".join(["Word"] * 300) + ", 10(1), 1\u20135."
    long_quote = "Smith, A. (2020) '" + ("Teachers' " * 80) + "views', Journal, 1(1), pp. 1-5."
    long_prose = ("of for the on in at to by from " * 200) + "Smith (2020)."

    t0 = time.process_time()
    apa.parse_references([long_commas])
    harvard.parse_references([long_quote])
    apa.parse_citations(long_prose)
    check(long_prose, style_id="apa7")
    elapsed = time.process_time() - t0
    assert elapsed < 2.0, f"Adversarial parse took {elapsed:.3f}s"


def test_docx_write_strips_xml_illegal_control_and_bidi_chars(tmp_path: Path) -> None:
    out = tmp_path / "sanitized_refs.docx"
    card = SourceCard(
        source_id="s1",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Smith\x00\ufffe", given="Ada\u202e"),),
        published_date=PartialDate(year=2023),
        title="Safe\x0bTitle\x1fCheck\u200f\uffff",
        publisher="Routledge\u2066\ud800",
        publisher_place="London",
    )
    res = generate((card,), style_id="apa7", output_docx=out)
    assert res.output_docx == str(out)
    _validate_openxml(out)
    snap = read_docx(out)
    ref_text = snap.reference_paragraphs[0].text
    assert "Smith, A." in ref_text
    assert "SafeTitleCheck" in ref_text
    with zipfile.ZipFile(out, "r") as zf:
        raw_xml = zf.read("word/document.xml").decode("utf-8")
    for bad in ("\x00", "\x0b", "\x1f", "\u202e", "\u200f", "\u2066", "\ufffe", "\uffff", "\ud800"):
        assert bad not in ref_text
        assert bad not in raw_xml


def test_generate_retracted_string_true_matches_boolean_true() -> None:
    base = {
        "type": "journal_article",
        "author": "Smith, A.",
        "year": "2023",
        "title": "Sample study",
        "container": "Nature",
        "volume": "10",
        "pages": "1-5",
    }
    for truthy in (True, "true", "TRUE", " True "):
        res = generate([{**base, "retracted": truthy}], style_id="apa7")
        assert any("retracted" in w.casefold() for w in res.warnings)
        assert any("retracted" in item.casefold() for item in res.before_you_submit)

    for falsy in (False, "false", "FALSE", "", None):
        res = generate([{**base, "retracted": falsy}], style_id="apa7")
        assert not any("retracted" in w.casefold() for w in res.warnings)
        assert not any("retracted" in item.casefold() for item in res.before_you_submit)


def test_docx_convert_preserves_appendix_after_shift_enter_br(tmp_path: Path) -> None:
    src = tmp_path / "br_appendix.docx"
    out = tmp_path / "br_appendix_apa.docx"

    doc = Document()
    doc.add_paragraph("Urban policy improved (Smith and Jones, 2023).")
    doc.add_heading("References", level=1)

    # Single References paragraph containing a reference + Shift+Enter + Appendix A + Question 1
    ref_p = doc.add_paragraph()
    ref_p.add_run("Smith, A. and Jones, B. (2023) 'Urban policy', ")
    ref_p.add_run("Transport Policy").italic = True
    ref_p.add_run(", 12(1), pp. 1-10.")
    br1 = OxmlElement("w:r")
    br1.append(OxmlElement("w:br"))
    ref_p._p.append(br1)
    ref_p.add_run("Appendix A: Survey")
    br2 = OxmlElement("w:r")
    br2.append(OxmlElement("w:br"))
    ref_p._p.append(br2)
    ref_p.add_run("Question 1: How often do you commute?")
    # Separate paragraph after the Shift+Enter appendix boundary must also survive untouched
    doc.add_paragraph("Question 2: What mode do you use?")
    doc.save(str(src))

    conv = convert(src, target_style="apa7", source_style="harvard_ctr", output_docx=out)
    assert conv.verdict == "ready", conv.issues
    _validate_openxml(out)

    out_doc = Document(str(out))
    texts = [p.text.strip() for p in out_doc.paragraphs if p.text.strip()]
    assert any("Smith, A., & Jones, B. (2023)." in t for t in texts)
    app_idx = texts.index("Appendix A: Survey")
    assert texts[app_idx + 1] == "Question 1: How often do you commute?"
    assert texts[app_idx + 2] == "Question 2: What mode do you use?"


def test_docx_convert_preserves_blank_paragraphs_with_page_break_or_bookmark(
    tmp_path: Path,
) -> None:
    src = tmp_path / "blank_allowlist.docx"
    out = tmp_path / "blank_allowlist_harvard.docx"

    doc = Document()
    doc.add_paragraph("Evidence shows progress (Smith & Jones, 2023).")
    doc.add_heading("References", level=1)

    # 1. Plain inert blank spacer (must be removed)
    doc.add_paragraph("   ")

    p1 = doc.add_paragraph()
    p1.add_run("Smith, A., & Jones, B. (2023). Urban policy. ")
    p1.add_run("Transport Policy").italic = True
    p1.add_run(", ")
    p1.add_run("12").italic = True
    p1.add_run("(1), 1\u201310.")

    # 2. Blank paragraph carrying an explicit page break (must be preserved)
    pb_p = doc.add_paragraph()
    pb_r = OxmlElement("w:r")
    pb_br = OxmlElement("w:br")
    pb_br.set(qn("w:type"), "page")
    pb_r.append(pb_br)
    pb_p._p.append(pb_r)

    # 3. Blank paragraph carrying a bookmark (must be preserved)
    bm_p = doc.add_paragraph()
    bm_s = OxmlElement("w:bookmarkStart")
    bm_s.set(qn("w:id"), "7")
    bm_s.set(qn("w:name"), "ref_anchor_mark")
    bm_e = OxmlElement("w:bookmarkEnd")
    bm_e.set(qn("w:id"), "7")
    bm_p._p.append(bm_s)
    bm_p._p.append(bm_e)

    doc.add_paragraph("Appendix A: Notes")
    doc.save(str(src))

    conv = convert(src, target_style="harvard_ctr", source_style="apa7", output_docx=out)
    assert conv.verdict == "ready", conv.issues
    _validate_openxml(out)

    with zipfile.ZipFile(out, "r") as zf:
        raw_xml = zf.read("word/document.xml").decode("utf-8")
    assert 'w:type="page"' in raw_xml
    assert 'w:name="ref_anchor_mark"' in raw_xml

    out_doc = Document(str(out))
    ref_heading_idx = next(
        i for i, p in enumerate(out_doc.paragraphs) if p.text.strip() == "References"
    )
    # The inert whitespace-only spacer right after References was removed
    assert "Smith, A. and Jones, B. (2023)" in out_doc.paragraphs[ref_heading_idx + 1].text


def test_merge_runs_linear_time_on_many_same_style_runs() -> None:
    from camp_cite.docx_io import _merge_runs
    from camp_cite.model import TextRun

    many = [TextRun("x") for _ in range(25_000)]
    t0 = time.process_time()
    merged = _merge_runs(many)
    elapsed = time.process_time() - t0
    assert len(merged) == 1
    assert len(merged[0].text) == 25_000
    assert elapsed < 2.0, f"_merge_runs on 25k runs took {elapsed:.3f}s"


def test_blank_spacer_rejects_tracked_paragraph_mark_revisions_in_ppr_and_rpr(
    tmp_path: Path,
) -> None:
    from camp_cite.docx_io import (
        DocxConvertedReference,
        _is_removable_blank_spacer,
        convert_docx_copy,
    )
    from camp_cite.model import TextRun
    from camp_cite.registry import get_style

    src = tmp_path / "tracked_blank_spacers.docx"
    out = tmp_path / "tracked_blank_spacers_out.docx"

    doc = Document()
    doc.add_paragraph("Body text (Smith, 2023).")
    doc.add_heading("References", level=1)

    p_ref = doc.add_paragraph("Smith, A. (2023). Example article. Nature, 1(1), 1-5.")
    assert p_ref is not None

    # 1. Blank paragraph with tracked paragraph-mark deletion inside <w:pPr><w:rPr><w:del .../>
    del_p = doc.add_paragraph()
    del_ppr = del_p._p.get_or_add_pPr()
    del_rpr = OxmlElement("w:rPr")
    del_el = OxmlElement("w:del")
    del_el.set(qn("w:id"), "11")
    del_el.set(qn("w:author"), "Reviewer")
    del_el.set(qn("w:date"), "2026-01-01T00:00:00Z")
    del_rpr.append(del_el)
    del_ppr.append(del_rpr)

    # 2. Blank paragraph with tracked paragraph-mark insertion inside <w:pPr><w:rPr><w:ins .../>
    ins_p = doc.add_paragraph()
    ins_ppr = ins_p._p.get_or_add_pPr()
    ins_rpr = OxmlElement("w:rPr")
    ins_el = OxmlElement("w:ins")
    ins_el.set(qn("w:id"), "12")
    ins_el.set(qn("w:author"), "Reviewer")
    ins_el.set(qn("w:date"), "2026-01-01T00:00:00Z")
    ins_rpr.append(ins_el)
    ins_ppr.append(ins_rpr)

    # 3. Blank paragraph with tracked change nested inside <w:r><w:rPr>
    run_rev_p = doc.add_paragraph()
    run_rev_r = OxmlElement("w:r")
    run_rev_rpr = OxmlElement("w:rPr")
    run_rev_el = OxmlElement("w:moveFrom")
    run_rev_el.set(qn("w:id"), "13")
    run_rev_rpr.append(run_rev_el)
    run_rev_r.append(run_rev_rpr)
    run_rev_p._p.append(run_rev_r)

    assert _is_removable_blank_spacer(del_p._p) is False
    assert _is_removable_blank_spacer(ins_p._p) is False
    assert _is_removable_blank_spacer(run_rev_p._p) is False

    doc.add_paragraph("Appendix A: Tail")
    doc.save(str(src))

    harvard = get_style("harvard_ctr")
    convert_docx_copy(
        src,
        out,
        converted_references=(
            DocxConvertedReference(
                text="Smith, A. (2023) 'Example article', Nature, 1(1), pp. 1-5.",
                runs=(TextRun("Smith, A. (2023) 'Example article', Nature, 1(1), pp. 1-5."),),
            ),
        ),
        target_layout=harvard.metadata.bibliography_layout,
        target_heading="References",
    )

    with zipfile.ZipFile(out, "r") as zf:
        raw_xml = zf.read("word/document.xml").decode("utf-8")
    assert 'w:id="11"' in raw_xml and "<w:del " in raw_xml
    assert 'w:id="12"' in raw_xml and "<w:ins " in raw_xml
    assert 'w:id="13"' in raw_xml and "<w:moveFrom " in raw_xml


def test_st_prefix_html_sanitization_dedupe_allcaps_issues_and_double_hyphen_pages() -> None:
    from camp_cite.coerce import mapping_to_source_card, sanitize_text_field
    from camp_cite.names import is_organisation_name, split_natural_person

    # 1. Compound surname prefix St. and Spanish particles los/las (positive + negative)
    assert split_natural_person("Clare St. John") == ("St. John", "Clare")
    assert split_natural_person("John St.") is None
    assert split_natural_person("First St.") is None
    assert split_natural_person("Ana de los Reyes") == ("de los Reyes", "Ana")
    assert split_natural_person("Elena de las Heras") == ("de las Heras", "Elena")
    assert split_natural_person("Carlos Reyes") == ("Reyes", "Carlos")
    assert is_organisation_name("Academies, John") is False
    assert is_organisation_name("Blake, Ada and Colette") is False
    assert is_organisation_name("Blake, Ada & Turner") is False
    assert is_organisation_name("Blake, Turner & Co.") is True
    assert is_organisation_name("Blake, Turner and Partners") is True

    # 2. HTML tags & entities stripped; math, placeholders, nested tags, and angle URLs handled safely
    assert (
        sanitize_text_field("Dynamics of <i>Escherichia coli</i> &amp; CO<sub>2</sub>")
        == "Dynamics of Escherichia coli & CO2"
    )
    assert sanitize_text_field("Significant at p < 0.05") == "Significant at p < 0.05"
    assert sanitize_text_field("For any n <s and m> 0") == "For any n <s and m> 0"
    assert sanitize_text_field("P(a<b>)") == "P(a<b>)"
    assert sanitize_text_field("<b<b>>text") == "text"
    assert sanitize_text_field("R&D <cost> & metrics") == "R&D <cost> & metrics"
    assert sanitize_text_field("See <https://example.org>") == "See <https://example.org>"
    assert sanitize_text_field("q?a=1&copy=2&not=0") == "q?a=1&copy=2&not=0"
    assert sanitize_text_field("&lt;script&gt;") == "&lt;script&gt;"
    assert sanitize_text_field("&#x202e;safe&#x00;") == "safe"
    assert sanitize_text_field("A &amp; B &#38; C &#x26; D") == "A & B & C & D"

    # 3. Exact duplicate contributors removed preserving first-seen order
    card = mapping_to_source_card(
        {
            "source_id": "S1",
            "source_type": "journal_article",
            "authors": ["SMITH, JANE", "SMITH, JANE", "Mononym"],
            "year": "2023",
            "title": "Urban transit trends",
            "container_title": "Journal of Transport",
            "volume": "14",
            "issue": "(3)",
            "pages": "pp. 12--28",
        }
    )
    assert len(card.authors) == 2
    assert card.authors[0].family == "SMITH"
    assert card.authors[1].family == "Mononym"

    # 4. ALL-CAPS normalization, wrapped issue parentheses, and double-hyphen ranges across all 3 styles
    for style_id, expected_snippet in (
        ("harvard_ctr", "pp. 12\u201328"),
        ("harvard_au", "pp. 12-28"),
        ("apa7", "12\u201328"),
    ):
        gen = generate([card], style_id=style_id)
        txt = gen.entries[0].text
        assert "SMITH" not in txt and "JANE" not in txt, (style_id, txt)
        assert "Smith, J" in txt, (style_id, txt)
        assert "((" not in txt and "no. (" not in txt, (style_id, txt)
        assert "--" not in txt and expected_snippet in txt, (style_id, txt)

    # Single-page negative check stays singular p. 42
    single = mapping_to_source_card(
        {
            "source_id": "S2",
            "source_type": "journal_article",
            "authors": ["Rowan, Ada"],
            "year": "2023",
            "title": "Single page note",
            "container_title": "Journal of Notes",
            "volume": "2",
            "pages": "42",
        }
    )
    assert "p. 42" in generate([single], style_id="harvard_ctr").entries[0].text
    assert "p. 42" in generate([single], style_id="harvard_au").entries[0].text

    # 3-letter VCC ALL-CAPS given names (ASH, ART) reduce to single initial in harvard_au
    from camp_cite.styles.harvard_au._raw_check import format_initials_stacked

    for given_caps, expected in (("ASH", "A"), ("ART", "A"), ("JA", "JA"), ("SRK", "SRK")):
        assert format_initials_stacked(given_caps) == expected


def test_coerce_control_parity_aliases_initial_dedupe_and_trailing_dots() -> None:
    from dataclasses import replace

    import pytest

    from camp_cite.coerce import (
        mapping_to_source_card,
        sanitize_text_field,
        source_card_to_mapping,
    )
    from camp_cite.model import TextRun
    from camp_cite.styles._style_common import collect_cited_cards, merge_runs

    assert sanitize_text_field("A&#x200b;&#x034f;&#x9b;&#x85;&#xE0100;B&nbsp;C\xa0D") == "AB C D"
    assert sanitize_text_field("A\x9b\u034f\U000e0100\u200c\u200dB") == "A\u200c\u200dB"
    assert sanitize_text_field("&lt;script&gt;") == "&lt;script&gt;"

    merged = merge_runs((TextRun("A\x9b\u034f\u200b\U000e0100\u200dB"),))
    assert merged == (TextRun("A\u200dB"),)
    with pytest.raises(ValueError, match=r"^bad1 is not in the list\.$"):
        collect_cited_cards(
            (),
            (CitationCluster("c1", "parenthetical", (CitationItem("bad\x9b\x85\u034f1"),)),),
        )

    chapter = mapping_to_source_card(
        {
            "source_id": "CH1",
            "source_type": "book_chapter",
            "authors": ["Fletcher, N.", "Fletcher, N", "Fletcher, Nora", "Rowe, B.."],
            "year": "2024",
            "title": "Chapter title",
            "book_title": "Edited Volume.. ",
            "retracted": True,
            "retraction_doi": "10.5555/ret&#x200b;\x9b\u034f",
        }
    )
    assert chapter.container_title == "Edited Volume"
    assert chapter.retraction_doi == "10.5555/ret"
    assert [(a.family, a.given) for a in chapter.authors] == [
        ("Fletcher", "N."),
        ("Fletcher", "Nora"),
        ("Rowe", "B."),
    ]
    raw_dirty_card = replace(chapter, retraction_doi="10.5555/dirty\x9b\u034f")
    assert source_card_to_mapping(raw_dirty_card)["retraction_doi"] == "10.5555/dirty"

    dot_us = mapping_to_source_card(
        {
            "source_id": "US1",
            "source_type": "journal_article",
            "authors": ["Lee, N.A.", "Lee, N. A.", "Lee, N A"],
            "container_title": "Journal of the U.S.. ",
        }
    )
    assert dot_us.container_title == "Journal of the U.S."
    assert len(dot_us.authors) == 1

    abbrev_journal = mapping_to_source_card(
        {
            "source_id": "J1",
            "source_type": "journal_article",
            "authors": ["Rowe, B."],
            "container_title": "J. Biol. Chem.",
        }
    )
    assert abbrev_journal.container_title == "J. Biol. Chem."
    assert abbrev_journal.authors[0].given == "B."

    messy_journal = SourceCard(
        source_id="MJ1",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor("Fletcher", "N."), Contributor("Fletcher", "N")),
        published_date=PartialDate(year=2024),
        title="Transit shifts",
        container_title="Transport Research Quarterly.. ",
        volume="10",
        issue="2",
        pages="12-20",
    )
    for style_id in ("harvard_ctr", "apa7", "harvard_au"):
        gen = generate([messy_journal], style_id=style_id)
        txt = gen.entries[0].text
        assert ".." not in txt, (style_id, txt)
        assert txt.count("Fletcher") == 1, (style_id, txt)
        chk = check(TextDraftInput(body="See (Fletcher, 2024).", references=txt), style_id=style_id)
        assert not any(i.code == "double-punctuation" for i in chk.issues), (style_id, chk.issues)

    from camp_cite.coerce import normalize_container_title

    t0 = time.process_time()
    assert normalize_container_title("." * 200_000 + "x.").endswith("x.")
    assert normalize_container_title("." * 200_000) == ""
    assert (time.process_time() - t0) < 0.5

    raw_id_card = replace(
        chapter,
        doi="10.5555/ok\x9b\u202e\u034f",
        url="https://example.org/doc?a=1&#x26;b=2\x9b\u202e\u034f",
    )
    projected = source_card_to_mapping(raw_id_card)
    assert projected["doi"] == "10.5555/ok"
    assert projected["url"] == "https://example.org/doc?a=1&#x26;b=2"

    ctrl_only_ret = SourceCard(
        source_id="R1",
        source_type=SourceType.BOOK,
        authors=(Contributor("Patel", "R."),),
        published_date=PartialDate(year=2024),
        title="Study",
        publisher="Press",
        publisher_place="Sydney",
        retracted=True,
        retraction_doi="\x9b\u202e\u034f",
    )
    au_diags = get_style("harvard_au").plan_document((ctrl_only_ret,), ()).extra["lean_diagnostics"]
    ret_diags = [d.message for d in au_diags if d.code == "RETRACTED_WORK"]
    assert ret_diags and "(notice DOI:" not in ret_diags[0]


def test_ctr_book_chapter_comma_after_editor_round_trip() -> None:
    harvard = get_style("harvard_ctr")
    card = SourceCard(
        source_id="ch1",
        source_type=SourceType.BOOK_CHAPTER,
        authors=(Contributor(family="Adams", given="R."),),
        editors=(Contributor(family="Benson", given="C."),),
        published_date=PartialDate(year=2023),
        title="Chapter title",
        container_title="Book Title",
        publisher="Publisher",
        pages="45-68",
    )
    ctr_line = generate((card,), style_id="harvard_ctr").entries[0].text
    assert "(ed.)," in ctr_line

    for ref_line, expected_ed_count in (
        (ctr_line, 1),
        (
            "Adams, R. (2023) 'Chapter title', in C. Benson and D. Patel (eds.), "
            "Book Title. Publisher, pp. 45\u201368.",
            2,
        ),
        (
            "Adams, R. (2023) 'Chapter title', in C. Benson (ed.) "
            "Book Title. Publisher, pp. 45\u201368.",
            1,
        ),
    ):
        parsed = harvard.parse_references((ref_line,))
        c = parsed[0].card
        assert c is not None
        assert c.source_type == SourceType.BOOK_CHAPTER, ref_line
        assert len(c.editors) == expected_ed_count
        assert c.editors[0].family == "Benson"
        assert c.container_title == "Book Title"
        assert c.publisher == "Publisher"
        assert c.pages in {"45-68", "45\u201368"}

    draft = TextDraftInput(body="Findings align (Adams, 2023).", references=ctr_line)
    rep_apa = convert(draft, target_style="apa7", source_style="harvard_ctr")
    assert rep_apa.verdict == "ready", rep_apa.issues
    assert rep_apa.citations_converted == 1
    assert "In C. Benson (Ed.)," in rep_apa.converted_text

    rep_au_no_city = convert(draft, target_style="harvard_au", source_style="harvard_ctr")
    assert rep_au_no_city.citations_converted == 1
    assert "in C Benson (ed.)," in rep_au_no_city.converted_text
    assert [i.code for i in rep_au_no_city.issues] == ["missing-target-field"]
    assert "book chapters" in rep_au_no_city.issues[0].message

    draft_with_city = TextDraftInput(
        body="Findings align (Adams, 2023).",
        references=(
            "Adams, R. (2023) 'Chapter title', in C. Benson (ed.), "
            "Book Title. London: Publisher, pp. 45\u201368."
        ),
    )
    for target, expected_marker in (
        ("apa7", "In C. Benson (Ed.),"),
        ("harvard_au", "in C Benson (ed.),"),
    ):
        rep = convert(draft_with_city, target_style=target, source_style="harvard_ctr")
        assert rep.verdict == "ready", (target, rep.issues)
        assert rep.citations_converted == 1
        assert expected_marker in rep.converted_text, (target, rep.converted_text)

    journal = harvard.parse_references(
        ("Adams, R. (2023) 'Article title', Policy Review, 12(1), pp. 10\u201320.",)
    )[0].card
    assert journal is not None
    assert journal.source_type == SourceType.JOURNAL_ARTICLE
    assert journal.editors == ()


def test_trailing_paren_org_abbreviation_links_across_styles() -> None:
    from camp_cite.styles._parse_common import lead_author_key

    assert lead_author_key("Coastal Hydrology Board (CHB)") == "coastal hydrology board"
    assert lead_author_key("Coastal Hydrology Board [CHB]") == "coastal hydrology board"
    assert lead_author_key("National Transport Commission (NTC)") == "national transport commission"
    assert lead_author_key("World Health Organization (WHO)") == "world health organization"

    # Negative guards: non-acronyms, jurisdictions, and mismatched acronyms are preserved
    assert lead_author_key("National Transport Commission (BOGUS)") == (
        "national transport commission (bogus)"
    )
    assert lead_author_key("Smith, J. (ed.)") == "smith"
    assert lead_author_key("Smith (eds.)") == "smith (eds.)"
    assert lead_author_key("Smith (2023)") == "smith (2023)"
    assert lead_author_key("Privacy Act 1988 (Cth)") == "privacy act 1988 (cth)"
    assert lead_author_key("Crimes Act 1900 (NSW)") == "crimes act 1900 (nsw)"
    assert lead_author_key("Housing Act 1985 (UK)") == "housing act 1985 (uk)"

    ctr_draft = TextDraftInput(
        body="Levels rose (Coastal Hydrology Board (CHB), 2023).",
        references=(
            "Coastal Hydrology Board (2023) 'Flow metrics', Hydrology Review, 4(2), pp. 10\u201320."
        ),
    )
    ck_ctr = check(ctr_draft, style_id="harvard_ctr")
    assert ck_ctr.verdict == "ready", ck_ctr.issues

    for target in ("apa7", "harvard_au"):
        rep = convert(ctr_draft, target_style=target, source_style="harvard_ctr")
        assert rep.verdict == "ready", (target, rep.issues)
        assert rep.citations_converted == 1
        body_out, refs_out = rep.converted_text.split("\n\nReferences\n", 1)
        ck_out = check(TextDraftInput(body=body_out, references=refs_out), style_id=target)
        assert ck_out.verdict == "ready", (target, ck_out.issues)

    # Mismatched abbreviation must still fail check() and convert()
    bogus_draft = TextDraftInput(
        body="Levels rose (Coastal Hydrology Board (BOGUS), 2023).",
        references=(
            "Coastal Hydrology Board (2023) 'Flow metrics', Hydrology Review, 4(2), pp. 10\u201320."
        ),
    )
    assert "orphan-citation" in {i.code for i in check(bogus_draft, style_id="harvard_ctr").issues}
    bogus_conv = convert(bogus_draft, target_style="apa7", source_style="harvard_ctr")
    assert bogus_conv.citations_converted == 0
    assert "unresolved-citation" in {i.code for i in bogus_conv.issues}


def test_non_latin_author_date_citations_check_convert_and_timing() -> None:
    from camp_cite.styles._parse_common import (
        is_plausible_author_phrase,
        parse_author_date_citations,
    )

    for valid_author in (
        "Иванов",
        "Иванов-Петров",
        "田中",
        "김철수",
        "Nguyễn",
        "शर्मा",
        "Αναγνωστόπουλος",
    ):
        assert is_plausible_author_phrase(valid_author) is True, valid_author

    for prose_non_author in (
        "в тексте",
        "примерно",
        "см. таблицу",
        "αυτό",
        "这是测试。",
        "注：",
        "see figure",
    ):
        assert is_plausible_author_phrase(prose_non_author) is False, prose_non_author

    assert (
        parse_author_date_citations(
            "Note (в 2023 году) and (примерно, 2023) and (これはテストです。2023)."
        )
        == ()
    )

    cases = (
        (
            {
                "harvard_ctr": "Study shows (Иванов, 2023).",
                "apa7": "Study shows (Иванов, 2023).",
                "harvard_au": "Study shows (Иванов 2023).",
            },
            "Иванов",
            {
                "harvard_ctr": "Иванов, А. (2023) 'River study', Hydrology Review, 4(2), pp. 10\u201320.",
                "apa7": "Иванов, А. (2023). River study. Hydrology Review, 4(2), 10\u201320.",
                "harvard_au": "Иванов, А 2023, 'River study', Hydrology Review, vol. 4, no. 2, pp. 10-20.",
            },
        ),
        (
            {
                "harvard_ctr": "Иванов (2023) reports gains.",
                "apa7": "Иванов (2023) reports gains.",
                "harvard_au": "Иванов (2023) reports gains.",
            },
            "Иванов",
            {
                "harvard_ctr": "Иванов, А. (2023) 'River study', Hydrology Review, 4(2), pp. 10\u201320.",
                "apa7": "Иванов, А. (2023). River study. Hydrology Review, 4(2), 10\u201320.",
                "harvard_au": "Иванов, А 2023, 'River study', Hydrology Review, vol. 4, no. 2, pp. 10-20.",
            },
        ),
        (
            {
                "harvard_ctr": "Study shows (田中, 2023).",
                "apa7": "Study shows (田中, 2023).",
                "harvard_au": "Study shows (田中 2023).",
            },
            "田中",
            {
                "harvard_ctr": "田中, 太郎 (2023) 'Urban study', Policy Review, 8(1), pp. 5\u201319.",
                "apa7": "田中, 太郎 (2023). Urban study. Policy Review, 8(1), 5\u201319.",
                "harvard_au": "田中, 太郎 2023, 'Urban study', Policy Review, vol. 8, no. 1, pp. 5-19.",
            },
        ),
        (
            {
                "harvard_ctr": "田中 (2023) reports gains.",
                "apa7": "田中 (2023) reports gains.",
                "harvard_au": "田中 (2023) reports gains.",
            },
            "田中",
            {
                "harvard_ctr": "田中, 太郎 (2023) 'Urban study', Policy Review, 8(1), pp. 5\u201319.",
                "apa7": "田中, 太郎 (2023). Urban study. Policy Review, 8(1), 5\u201319.",
                "harvard_au": "田中, 太郎 2023, 'Urban study', Policy Review, vol. 8, no. 1, pp. 5-19.",
            },
        ),
    )

    for bodies_by_style, author, refs_by_style in cases:
        for style_id, ref in refs_by_style.items():
            body = bodies_by_style[style_id]
            ck = check(TextDraftInput(body=body, references=ref), style_id=style_id)
            assert ck.verdict == "ready", (author, style_id, ck.issues)
            for target_id in ("harvard_ctr", "apa7", "harvard_au"):
                if target_id == style_id:
                    continue
                cv = convert(
                    TextDraftInput(body=body, references=ref),
                    target_style=target_id,
                    source_style=style_id,
                )
                assert cv.verdict == "ready", (author, style_id, target_id, cv.issues)
                assert cv.citations_converted == 1, (author, style_id, target_id, cv.converted_text)

    # Verify CJK family, given reference parses as one author, not two
    cjk_card = (
        get_style("harvard_ctr")
        .parse_references(
            ("田中, 太郎 (2023) 'Urban study', Policy Review, 8(1), pp. 5\u201319.",)
        )[0]
        .card
    )
    assert cjk_card is not None
    assert len(cjk_card.authors) == 1
    assert cjk_card.authors[0].family == "田中"
    assert cjk_card.authors[0].given == "太郎"

    repeated = ("Иванов " * 5000) + "(Иванов, 2023) " + ("田中" * 10000) + " (田中, 2023)"
    t0 = time.process_time()
    cands = parse_author_date_citations(repeated)
    is_plausible_author_phrase("田中" * 40)
    is_plausible_author_phrase("Иванов" * 15)
    elapsed = time.process_time() - t0
    assert len(cands) == 2
    assert elapsed < 1.0, f"Repeated non-Latin parse took {elapsed:.3f}s"
