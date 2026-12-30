"""Comprehensive tests for Camp Cite style parsers, scoped convert(), and surgical .docx conversion."""

from __future__ import annotations

import os
import time
import zipfile
from pathlib import Path
from typing import Any

from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from openxml_audit import OpenXmlValidator

from camp_cite import (
    Contributor,
    FieldProvenance,
    PartialDate,
    SourceCard,
    SourceType,
    TextDraftInput,
    convert,
    get_style,
    read_docx,
)
from camp_cite.styles.apa7 import Apa7Plugin
from camp_cite.styles.harvard_ctr import HarvardCtrPlugin

# ---------------------------------------------------------------------------
# Helpers for building synthetic test .docx fixtures
# ---------------------------------------------------------------------------


def _save_clean_harvard_docx(path: Path, *, with_appendix: bool = True) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    doc.add_heading("Urban Transport Policy Review", level=1)
    doc.add_paragraph(
        "Recent evidence confirms major gains (Smith and Jones, 2023, p. 15). "
        "Earlier work noted similar trends (Brown, Patel and Lee, 2021). "
        'A direct quote "kept verbatim (Smith and Jones, 2023)" must stay untouched. '
        "Secondary discussion appeared later (Freud, 1900, cited in Smith and Jones, 2023). "
        "Undated commentary also noted this (Adams, no date). "
        "In (2020), Figure 1 (2020) and Section 3 (2022) showed baseline figures."
    )
    doc.add_paragraph("Four-author studies also agreed (Taylor et al., 2022).")
    doc.add_heading("References", level=1)

    refs = [
        (
            "Adams, C. (no date) ",
            "Transit notes",
            ". Available at: https://example.org/notes (Accessed: 14 May 2024).",
        ),
        (
            "Brown, K., Patel, D. and Lee, M. (2021) 'Bus lane expansion', ",
            "Transport Studies",
            ", 18(4), pp. 40-55.",
        ),
        (
            "Smith, A. and Jones, B. (2023) 'Urban congestion pricing', ",
            "Transport Policy",
            ", 128(2), pp. 12-28. Available at: doi:10.1000/example.s1.",
        ),
        (
            "Taylor, R., Khan, S., Evans, T. and Wu, L. (2022) 'Rail access', ",
            "Journal of Mobility",
            ", 9(1), pp. 1-14.",
        ),
    ]
    for pre, ital, post in refs:
        p = doc.add_paragraph()
        p.add_run(pre)
        r = p.add_run(ital)
        r.italic = True
        if post:
            p.add_run(post)

    if with_appendix:
        # Deliberately unstyled plain-text Appendix heading (Normal style, not Heading 1)
        doc.add_paragraph("Appendix A: Raw Survey Instrument")
        doc.add_paragraph("Question 1: How often do you commute by rail?")
    doc.save(str(path))
    return path


def _save_clean_apa_docx(path: Path, *, include_book: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    doc.add_heading("Urban Transport Policy Review", level=1)
    doc.add_paragraph(
        "Recent evidence confirms major gains (Smith & Jones, 2023, p. 15). "
        "Three-author work is shortened in APA (Brown et al., 2021). "
        "Four-author work stays shortened in Harvard too (Taylor et al., 2022). "
        "Secondary theory appeared later (Freud, 1900, as cited in Smith & Jones, 2023). "
        "Undated commentary noted this (Adams, n.d.). "
        "Direct quote “stays untouched (Smith & Jones, 2023)” in prose."
    )
    if include_book:
        doc.add_paragraph("Foundational theory is reviewed in detail (Clark, 2020).")
    doc.add_heading("References", level=1)

    p1 = doc.add_paragraph()
    p1.add_run("Adams, C. (n.d.). ")
    r1 = p1.add_run("Transit notes")
    r1.italic = True
    p1.add_run(". https://example.org/notes")

    p2 = doc.add_paragraph()
    p2.add_run("Brown, K., Patel, D., & Lee, M. (2021). Bus lane expansion. ")
    r2 = p2.add_run("Transport Studies")
    r2.italic = True
    p2.add_run(", ")
    r2v = p2.add_run("18")
    r2v.italic = True
    p2.add_run("(4), 40\u201355.")

    if include_book:
        p_b = doc.add_paragraph()
        p_b.add_run("Clark, E. (2020). ")
        rb = p_b.add_run("Urban economics")
        rb.italic = True
        p_b.add_run(" (2nd ed.). Routledge.")

    p3 = doc.add_paragraph()
    p3.add_run("Smith, A., & Jones, B. (2023). Urban congestion pricing. ")
    r3 = p3.add_run("Transport Policy")
    r3.italic = True
    p3.add_run(", ")
    r3v = p3.add_run("128")
    r3v.italic = True
    p3.add_run("(2), 12\u201328. https://doi.org/10.1000/example.s1")

    p4 = doc.add_paragraph()
    p4.add_run("Taylor, R., Khan, S., Evans, T., & Wu, L. (2022). Rail access. ")
    r4 = p4.add_run("Journal of Mobility")
    r4.italic = True
    p4.add_run(", ")
    r4v = p4.add_run("9")
    r4v.italic = True
    p4.add_run("(1), 1\u201314.")

    doc.add_paragraph("Appendix A: Coding Notes")
    doc.add_paragraph("Unchanged appendix note for coders.")
    doc.save(str(path))
    return path


def _add_complex_field_paragraph(
    doc: Any,
    *,
    prefix: str,
    instr: str,
    visible: str,
    suffix: str,
) -> None:
    p = doc.add_paragraph()
    if prefix:
        p.add_run(prefix)
    for kind in ("begin", "instr", "separate", "vis", "end"):
        r = OxmlElement("w:r")
        if kind == "begin":
            fc = OxmlElement("w:fldChar")
            fc.set(qn("w:fldCharType"), "begin")
            r.append(fc)
        elif kind == "instr":
            it = OxmlElement("w:instrText")
            it.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            it.text = instr
            r.append(it)
        elif kind == "separate":
            fc = OxmlElement("w:fldChar")
            fc.set(qn("w:fldCharType"), "separate")
            r.append(fc)
        elif kind == "vis":
            t = OxmlElement("w:t")
            t.text = visible
            r.append(t)
        else:
            fc = OxmlElement("w:fldChar")
            fc.set(qn("w:fldCharType"), "end")
            r.append(fc)
        p._p.append(r)
    if suffix:
        p.add_run(suffix)


def _inject_zip_member(src_docx: Path, dest_docx: Path, member_name: str, payload: bytes) -> Path:
    with zipfile.ZipFile(src_docx, "r") as zin, zipfile.ZipFile(dest_docx, "w") as zout:
        for info in zin.infolist():
            if info.filename != member_name:
                zout.writestr(info, zin.read(info.filename))
        zout.writestr(member_name, payload)
    return dest_docx


# ---------------------------------------------------------------------------
# 1. Style Parser Unit Tests (Harvard CTR & APA 7th)
# ---------------------------------------------------------------------------


def test_style_plugins_advertise_supports_parse_and_parse_all_8_source_types() -> None:
    harvard = get_style("harvard_ctr")
    apa = get_style("apa7")
    assert isinstance(harvard, HarvardCtrPlugin)
    assert isinstance(apa, Apa7Plugin)
    assert harvard.metadata.capabilities.supports_parse is True
    assert apa.metadata.capabilities.supports_parse is True

    harvard_lines = [
        "Smith, A. and Jones, B. (2023) 'Urban Policy with MixedCase Acronym', Transport Policy, 128(2), pp. 12-28. Available at: doi:10.1000/example.1.",
        "Clark, E. (2020) Urban Economics. 2nd edn. London: Routledge.",
        "Brown, K. (2021) 'Transit equity', in C. Patel and D. Lee (eds) Handbook of Transport. London: Routledge, pp. 45-62.",
        "World Health Organization (2023) Air quality guidelines. Available at: https://example.org/air (Accessed: 14 May 2024).",
        "Davis, M. (2023) 'City expands bus lanes', The Guardian, 14 May. Available at: https://example.org/news (Accessed: 15 May 2023).",
        "HM Treasury (2022) Autumn statement. Policy Paper 42. London: HM Treasury.",
        "Ng, P. et al. (2024) 'Neural traffic models', arXiv [Preprint]. Available at: https://arxiv.org/abs/2401.12345.",
        "Kim, S. (2022) Acoustic patterns in speech. PhD thesis. University of Leeds.",
        "Completely unparseable garbage line without year or structure",
    ]
    h_parsed = harvard.parse_references(harvard_lines)
    assert len(h_parsed) == len(harvard_lines)

    expected_types = [
        SourceType.JOURNAL_ARTICLE,
        SourceType.BOOK,
        SourceType.BOOK_CHAPTER,
        SourceType.WEBPAGE,
        SourceType.NEWS_ARTICLE,
        SourceType.REPORT,
        SourceType.PREPRINT,
        SourceType.THESIS,
    ]
    for cand, exp_type in zip(h_parsed[:-1], expected_types, strict=True):
        assert cand.confidence in {"high", "medium"}
        assert cand.card is not None
        assert cand.card.source_type == exp_type
        assert cand.card.field_provenance.get("title") == FieldProvenance.PARSED_REFERENCE
        assert cand.card.field_provenance.get("published_date") == FieldProvenance.PARSED_REFERENCE

    # Check specific parsed fields on Harvard entries
    assert h_parsed[0].card is not None
    assert h_parsed[0].card.doi == "10.1000/example.1"
    assert h_parsed[0].card.volume == "128"
    assert h_parsed[0].card.issue == "2"
    assert h_parsed[0].card.pages == "12-28"
    assert h_parsed[1].card is not None
    assert h_parsed[1].card.publisher_place == "London"
    assert h_parsed[1].card.publisher == "Routledge"
    assert h_parsed[1].card.edition == "2nd"
    assert h_parsed[2].card is not None
    assert len(h_parsed[2].card.editors) == 2
    assert h_parsed[2].card.pages == "45-62"
    assert h_parsed[3].card is not None
    assert h_parsed[3].card.accessed_date == PartialDate(year=2024, month=5, day=14)
    assert h_parsed[6].card is not None
    assert h_parsed[6].card.has_et_al is True
    assert h_parsed[6].card.arxiv_id == "2401.12345"
    assert h_parsed[7].card is not None
    assert h_parsed[7].card.institution == "University of Leeds"
    assert h_parsed[-1].confidence == "low"
    assert h_parsed[-1].card is None
    assert "unparsed-reference" in h_parsed[-1].warnings

    apa_lines = [
        "Smith, A., & Jones, B. (2023). Urban Policy with MixedCase Acronym. Transport Policy, 128(2), 12\u201328. https://doi.org/10.1000/example.1",
        "Clark, E. (2020). Urban economics (2nd ed.). Routledge.",
        "Brown, K. (2021). Transit equity. In C. Patel & D. Lee (Eds.), Handbook of transport (2nd ed., pp. 45\u201362). Routledge.",
        "World Health Organization. (n.d.). Live tracker. Transit Monitor. Retrieved May 14, 2024, from https://example.org/tracker",
        "Davis, M. (2023, May 14). City expands bus lanes. The Guardian. https://example.org/news",
        "HM Treasury. (2022). Autumn statement (Policy Paper No. 42). https://example.org/report",
        "Ng, P. (2024). Neural traffic models. arXiv. https://arxiv.org/abs/2401.12345",
        "Kim, S. (2022). Acoustic patterns in speech [Doctoral dissertation, University of Leeds]. White Rose eTheses. https://example.org/thesis",
        "Not a valid APA reference",
    ]
    a_parsed = apa.parse_references(apa_lines)
    assert len(a_parsed) == len(apa_lines)
    for cand, exp_type in zip(a_parsed[:-1], expected_types, strict=True):
        assert cand.confidence in {"high", "medium"}
        assert cand.card is not None
        assert cand.card.source_type == exp_type
        assert cand.card.field_provenance.get("title") == FieldProvenance.PARSED_REFERENCE
    assert a_parsed[3].card is not None
    assert a_parsed[3].card.is_dynamic_web is True
    assert a_parsed[3].card.accessed_date == PartialDate(year=2024, month=5, day=14)
    assert a_parsed[-1].confidence == "low"
    assert a_parsed[-1].card is None


def test_parsers_enforce_strict_urlsplit_doi_host_and_skip_quoted_citations() -> None:
    apa = Apa7Plugin()
    # Spoofed doi.org in path or subdomain MUST NOT be treated as a DOI!
    spoofed = apa.parse_references(
        "Smith, A. (2023). Spoof test. https://evil.example/doi.org/10.1000/fake"
    )
    assert spoofed[0].card is not None
    assert spoofed[0].card.doi == ""
    assert spoofed[0].card.url == "https://evil.example/doi.org/10.1000/fake"

    # Quoted citations (straight and curly) MUST be skipped; unquoted citations return exact offsets
    text = (
        'He wrote "quoted claim (Smith & Jones, 2023)" and also '
        "“curly quoted Smith (2022) claim”. "
        "Outside quotes (Smith & Jones, 2023, p. 12) and Brown et al. (2021) are parsed."
    )
    cands = apa.parse_citations(text)
    assert [c.raw_text for c in cands] == [
        "(Smith & Jones, 2023, p. 12)",
        "Brown et al. (2021)",
    ]
    for cand in cands:
        assert text[cand.start : cand.end] == cand.raw_text


# ---------------------------------------------------------------------------
# 2. End-to-End Round-Trips: Harvard CTR <-> APA 7th (Text & .docx)
# ---------------------------------------------------------------------------


def test_convert_harvard_to_apa7_text_and_docx_roundtrip_preserves_prose_and_appendix(
    tmp_path: Path,
) -> None:
    src_docx = _save_clean_harvard_docx(tmp_path / "essay-harvard.docx", with_appendix=True)
    original_bytes = src_docx.read_bytes()
    out_docx = tmp_path / "essay-apa7.docx"

    rep = convert(src_docx, target_style="apa7", output_docx=out_docx)
    assert rep.verdict == "ready", rep.summary
    assert rep.source_style_id == "harvard_ctr"
    assert rep.target_style_id == "apa7"
    assert rep.prose_words_changed == 0
    assert rep.citations_converted == 5
    assert rep.citations_unchanged_for_review == 0
    assert rep.references_converted == 4
    assert rep.references_unchanged_for_review == 0
    assert rep.before_you_submit == ()
    assert 1 <= len(rep.preview_examples) <= 3
    assert Path(rep.output_docx).resolve() == out_docx.resolve()

    # Original file is 100% byte-for-byte untouched!
    assert src_docx.read_bytes() == original_bytes

    # Converted .docx passes OpenXML schema validation cleanly!
    validation = OpenXmlValidator().validate(str(out_docx))
    assert validation.is_valid, [str(err) for err in validation.errors]

    snap = read_docx(out_docx)
    body_text = "\n".join(p.text for p in snap.body_paragraphs)
    refs_text = "\n".join(p.text for p in snap.reference_paragraphs)

    # Verified conversions in body
    assert "(Smith & Jones, 2023, p. 15)" in body_text
    assert "(Brown et al., 2021)" in body_text
    assert "(Freud, 1900, as cited in Smith & Jones, 2023)" in body_text
    assert "(Adams, n.d.)" in body_text
    assert "(Taylor et al., 2022)" in body_text
    # Direct quote stayed 100% untouched!
    assert '"kept verbatim (Smith and Jones, 2023)"' in body_text
    # Negative-context prose guards stayed untouched!
    assert "In (2020), Figure 1 (2020) and Section 3 (2022)" in body_text

    # Verified conversions in References + italic runs
    assert "https://doi.org/10.1000/example.s1" in refs_text
    assert "Available at:" not in refs_text
    assert "(Accessed:" not in refs_text
    assert "(n.d.)." in refs_text
    assert "[missing" not in refs_text.casefold()
    # Italic runs for journal & volume in APA 7th
    smith_ref = next(p for p in snap.reference_paragraphs if p.text.startswith("Smith, A."))
    italic_spans = [r.text for r in smith_ref.runs if r.italic]
    assert "Transport Policy" in italic_spans
    assert "128" in italic_spans

    # Unstyled Appendix A preserved intact after References!
    doc_out = Document(str(out_docx))
    all_paras = [p.text for p in doc_out.paragraphs]
    assert "Appendix A: Raw Survey Instrument" in all_paras
    assert "Question 1: How often do you commute by rail?" in all_paras


def test_convert_apa7_to_harvard_expands_3_authors_and_flags_missing_place_offline_vs_resolver(
    tmp_path: Path,
) -> None:
    src_docx = _save_clean_apa_docx(tmp_path / "essay-apa.docx", include_book=True)
    orig_bytes = src_docx.read_bytes()
    out_offline = tmp_path / "essay-harvard-offline.docx"

    # 1. Offline default: CTR 13th omits place of publication on books; only R1 (webpage lacking accessed_date) triggers needs_input
    rep_off = convert(src_docx, target_style="harvard_ctr", output_docx=out_offline)
    assert rep_off.verdict == "needs_input", rep_off.issues
    assert rep_off.source_style_id == "apa7"
    assert rep_off.target_style_id == "harvard_ctr"
    assert rep_off.prose_words_changed == 0
    assert rep_off.fields_enriched_online == 0
    assert rep_off.used_online_lookup is False
    assert src_docx.read_bytes() == orig_bytes
    assert any("accessed" in item.casefold() for item in rep_off.before_you_submit)
    assert not any("place of publication" in item.casefold() for item in rep_off.before_you_submit)

    validation = OpenXmlValidator().validate(str(out_offline))
    assert validation.is_valid, [str(err) for err in validation.errors]

    snap = read_docx(out_offline)
    body_text = "\n".join(p.text for p in snap.body_paragraphs)
    refs_text = "\n".join(p.text for p in snap.reference_paragraphs)

    # 3-author APA et al. expands to all 3 authors in Harvard CTR!
    assert "(Brown, Patel and Lee, 2021)" in body_text
    # 4-author stays et al. with italic et al. run!
    assert "(Taylor et al., 2022)" in body_text
    taylor_body = next(p for p in snap.body_paragraphs if "Taylor et al." in p.text)
    assert any(r.italic and "et al." in r.text for r in taylor_body.runs)
    # Other conversions
    assert "(Smith and Jones, 2023, p. 15)" in body_text
    assert "(Freud, 1900, cited in Smith and Jones, 2023)" in body_text
    assert "(Adams, no date)" in body_text
    # Curly direct quote untouched!
    assert "“stays untouched (Smith & Jones, 2023)”" in body_text
    # Zero [missing ...] brackets in converted references!
    assert "[missing" not in refs_text.casefold()
    assert "Available at: https://doi.org/10.1000/example.s1" in refs_text
    assert "London: Routledge." not in refs_text
    # Appendix preserved verbatim!
    out_doc = Document(str(out_offline))
    assert "Appendix A: Coding Notes" in [p.text for p in out_doc.paragraphs]

    # 2. Opt-in MetadataResolver fills publisher_place with verified provenance when targeting harvard_au!
    queries_seen: list[tuple[str, str, int | None]] = []

    class _FakeResolver:
        def resolve_doi(self, doi: str) -> SourceCard | None:
            del doi
            return None

        def resolve_query(
            self,
            *,
            title: str = "",
            author: str = "",
            year: int | None = None,
        ) -> tuple[SourceCard, ...]:
            queries_seen.append((title, author, year))
            if "urban economics" in title.casefold():
                return (
                    SourceCard(
                        source_id="res-book",
                        source_type=SourceType.BOOK,
                        authors=(Contributor(family="Clark", given="E."),),
                        published_date=PartialDate(year=2020),
                        title="Urban economics",
                        publisher="Routledge",
                        publisher_place="London",
                        field_provenance={"publisher_place": FieldProvenance.CROSSREF},
                    ),
                )
            return ()

    out_au_off = tmp_path / "essay-au-offline.docx"
    rep_au_off = convert(src_docx, target_style="harvard_au", output_docx=out_au_off)
    assert rep_au_off.verdict == "needs_input"
    assert any("place of publication" in item.casefold() for item in rep_au_off.before_you_submit)

    out_online = tmp_path / "essay-au-online.docx"
    rep_on = convert(
        src_docx,
        target_style="harvard_au",
        output_docx=out_online,
        resolver=_FakeResolver(),
    )
    assert rep_on.used_online_lookup is True
    assert rep_on.fields_enriched_online >= 1
    assert any(q[0] == "Urban economics" and q[1] == "Clark" and q[2] == 2020 for q in queries_seen)
    # Never sent prose to resolver
    assert all("Recent evidence" not in q[0] for q in queries_seen)
    snap_on = read_docx(out_online)
    refs_on = "\n".join(p.text for p in snap_on.reference_paragraphs)
    assert "Routledge, London." in refs_on or "London" in refs_on


def test_convert_strict_path_only_reading_for_str_and_text_draft_input(tmp_path: Path) -> None:
    corrupt_file = tmp_path / "corrupt.docx"
    corrupt_file.write_bytes(b"definitely not a zip")

    # Passing a path string as str or TextDraftInput NEVER opens the file on disk
    rep_str = convert(str(corrupt_file), target_style="apa7")
    assert rep_str.verdict == "refused"
    assert rep_str.issues[0].code == "empty-input"  # NOT corrupt-docx!

    rep_tdi = convert(TextDraftInput(body=str(corrupt_file)), target_style="apa7")
    assert rep_tdi.verdict == "refused"
    assert rep_tdi.issues[0].code == "empty-input"

    # Passing Path opens the file and refuses corrupt-docx
    rep_path = convert(corrupt_file, target_style="apa7")
    assert rep_path.verdict == "refused"
    assert rep_path.issues[0].code == "corrupt-docx"


# ---------------------------------------------------------------------------
# 3. Full Refusal Matrix Tests (zero output file written!)
# ---------------------------------------------------------------------------


def test_convert_refusal_matrix_file_safety_and_overwrite(tmp_path: Path) -> None:
    clean_doc = _save_clean_harvard_docx(tmp_path / "clean.docx")
    out_doc = tmp_path / "should-not-exist.docx"

    # 1. Legacy .doc
    legacy = tmp_path / "old.doc"
    legacy.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64)
    r_doc = convert(legacy, target_style="apa7", output_docx=out_doc)
    assert r_doc.verdict == "refused" and r_doc.issues[0].code == "legacy-doc"
    assert not out_doc.exists()

    # 2. Encrypted .docx
    enc = tmp_path / "enc.docx"
    enc.write_bytes(b"\xd0\xcf\x11\xe0" + b"EncryptionInfo" + b"\x00" * 32)
    r_enc = convert(enc, target_style="apa7", output_docx=out_doc)
    assert r_enc.verdict == "refused" and r_enc.issues[0].code == "encrypted-docx"
    assert not out_doc.exists()

    # 3. UTF-16LE XXE / DOCTYPE in .docx
    xxe_xml = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE foo [<!ENTITY x "y">]><w:document/>'.encode(
        "utf-16le"
    )
    xxe_doc = _inject_zip_member(clean_doc, tmp_path / "xxe.docx", "word/document.xml", xxe_xml)
    r_xxe = convert(xxe_doc, target_style="apa7", output_docx=out_doc)
    assert r_xxe.verdict == "refused" and r_xxe.issues[0].code == "unsafe-xml"
    assert not out_doc.exists()

    # 4. Symlink input & symlink output
    sym_in = tmp_path / "sym-in.docx"
    os.symlink(clean_doc, sym_in)
    r_sym_in = convert(sym_in, target_style="apa7", output_docx=out_doc)
    assert r_sym_in.verdict == "refused" and r_sym_in.issues[0].code == "symlink-refused"
    assert not out_doc.exists()

    sym_out = tmp_path / "sym-out.docx"
    os.symlink(tmp_path / "target-dummy.docx", sym_out)
    r_sym_out = convert(clean_doc, target_style="apa7", output_docx=sym_out)
    assert r_sym_out.verdict == "refused" and r_sym_out.issues[0].code == "symlink-refused"

    # 5. Same-file overwrite ALWAYS refused even when overwrite=True!
    r_same = convert(clean_doc, target_style="apa7", output_docx=clean_doc, overwrite=True)
    assert r_same.verdict == "refused" and r_same.issues[0].code == "same-file-overwrite"

    # 6. Existing output refused when overwrite=False, allowed when overwrite=True
    existing = tmp_path / "existing.docx"
    existing.write_bytes(b"KEEP_ME")
    r_ex = convert(clean_doc, target_style="apa7", output_docx=existing, overwrite=False)
    assert r_ex.verdict == "refused" and r_ex.issues[0].code == "file-exists"
    assert existing.read_bytes() == b"KEEP_ME"

    r_ov = convert(clean_doc, target_style="apa7", output_docx=existing, overwrite=True)
    assert r_ov.verdict == "ready"
    assert existing.read_bytes() != b"KEEP_ME"


def test_convert_refusal_matrix_styles_mixed_and_missing_references() -> None:
    # 1. Unsupported target & source styles
    r_unsup = convert("Text (Smith, 2020).", target_style="vancouver")
    assert r_unsup.verdict == "refused" and r_unsup.issues[0].code == "unsupported-style"

    r_unsup_src = convert("Text (Smith, 2020).", source_style="ieee", target_style="apa7")
    assert r_unsup_src.verdict == "refused" and r_unsup_src.issues[0].code == "unsupported-style"

    # 2. Same source and target style (explicit & auto-detected)
    r_same_exp = convert("Text (Smith, 2020).", source_style="apa7", target_style="apa7")
    assert (
        r_same_exp.verdict == "refused"
        and r_same_exp.issues[0].code == "same-source-and-target-style"
    )

    r_same_auto = convert(
        TextDraftInput(
            body="Text (Smith & Jones, 2023).",
            references="Smith, A., & Jones, B. (2023). Policy. Journal of Policy, 10(1), 1\u201310. https://doi.org/10.1000/a",
        ),
        target_style="apa7",
    )
    assert (
        r_same_auto.verdict == "refused"
        and r_same_auto.issues[0].code == "same-source-and-target-style"
    )

    # 3. Mixed styles: both & and and parentheticals
    r_mixed_conj = convert(
        TextDraftInput(
            body="First (Smith & Jones, 2023) and second (Brown and Lee, 2022).",
            references=(
                "Brown, K. and Lee, M. (2022) 'Bus lanes', Transport Policy, 10(1), pp. 1-5.\n"
                "Smith, A. and Jones, B. (2023) 'Rail', Transport Policy, 11(2), pp. 6-12."
            ),
        ),
        target_style="apa7",
    )
    assert r_mixed_conj.verdict == "refused" and r_mixed_conj.issues[0].code == "mixed-source-style"

    # 4. Mixed styles: numeric [1] mixed with author-year
    r_mixed_num = convert(
        TextDraftInput(
            body="Numeric claim [1] alongside author-year (Smith and Jones, 2023).",
            references="Smith, A. and Jones, B. (2023) 'Rail', Transport Policy, 11(2), pp. 6-12.",
        ),
        target_style="apa7",
    )
    assert r_mixed_num.verdict == "refused" and r_mixed_num.issues[0].code == "mixed-source-style"

    # 5. Missing or completely unparseable References when body contains citations
    r_no_refs = convert(
        TextDraftInput(body="Body cites a source (Smith and Jones, 2023).", references=""),
        target_style="apa7",
    )
    assert r_no_refs.verdict == "refused"
    assert r_no_refs.issues[0].code == "missing-or-unparseable-references"

    r_bad_refs = convert(
        TextDraftInput(
            body="Body cites a source (Smith and Jones, 2023).",
            references="Just a broken line with no year or structure at all",
        ),
        target_style="apa7",
    )
    assert r_bad_refs.verdict == "refused"
    assert r_bad_refs.issues[0].code == "missing-or-unparseable-references"


def test_convert_refusal_matrix_destructive_docx_structures_and_zotero_flatten_opt_in(
    tmp_path: Path,
) -> None:
    base = _save_clean_harvard_docx(tmp_path / "base.docx")
    out_refused = tmp_path / "never-written.docx"

    # 1. Track Changes (<w:ins>) -> refused
    doc_tc = Document(str(base))
    ins_el = parse_xml(
        f'<w:ins {nsdecls("w")} w:id="1" w:author="Editor" w:date="2025-01-01T00:00:00Z">'
        "<w:r><w:t> tracked edit</w:t></w:r></w:ins>"
    )
    doc_tc.paragraphs[1]._p.append(ins_el)
    tc_path = tmp_path / "tracked.docx"
    doc_tc.save(str(tc_path))
    r_tc = convert(tc_path, target_style="apa7", output_docx=out_refused)
    assert r_tc.verdict == "refused" and r_tc.issues[0].code == "tracked-changes-refused"
    assert not out_refused.exists()

    # 2. Comments (word/comments.xml) -> refused
    comments_xml = (
        f"<w:comments {nsdecls('w')}>"
        '<w:comment w:id="1" w:author="Tutor"><w:p><w:r><w:t>Check source</w:t></w:r></w:p></w:comment>'
        "</w:comments>"
    ).encode()
    cm_path = _inject_zip_member(
        base, tmp_path / "comments.docx", "word/comments.xml", comments_xml
    )
    r_cm = convert(cm_path, target_style="apa7", output_docx=out_refused)
    assert r_cm.verdict == "refused" and r_cm.issues[0].code == "comments-refused"
    assert not out_refused.exists()

    # 3. Footnotes (word/footnotes.xml) -> refused
    fn_xml = (
        f"<w:footnotes {nsdecls('w')}>"
        '<w:footnote w:id="1"><w:p><w:r><w:t>A substantive footnote.</w:t></w:r></w:p></w:footnote>'
        "</w:footnotes>"
    ).encode()
    fn_path = _inject_zip_member(base, tmp_path / "footnotes.docx", "word/footnotes.xml", fn_xml)
    r_fn = convert(fn_path, target_style="apa7", output_docx=out_refused)
    assert r_fn.verdict == "refused" and r_fn.issues[0].code == "footnotes-endnotes-refused"
    assert not out_refused.exists()

    # 4. Text box (<w:txbxContent>) -> refused
    doc_tb = Document(str(base))
    tb_el = parse_xml(
        f'<w:r {nsdecls("w")}><w:pict><v:shape xmlns:v="urn:schemas-microsoft-com:vml">'
        "<v:textbox><w:txbxContent><w:p><w:r><w:t>Sidebar box</w:t></w:r></w:p></w:txbxContent></v:textbox>"
        "</v:shape></w:pict></w:r>"
    )
    doc_tb.paragraphs[1]._p.append(tb_el)
    tb_path = tmp_path / "textbox.docx"
    doc_tb.save(str(tb_path))
    r_tb = convert(tb_path, target_style="apa7", output_docx=out_refused)
    assert r_tb.verdict == "refused" and r_tb.issues[0].code == "text-boxes-refused"
    assert not out_refused.exists()

    # 5. Zotero / EndNote third-party citation fields: refused by default, allowed with allow_flatten_fields=True
    z_doc = Document()
    _add_complex_field_paragraph(
        z_doc,
        prefix="Zotero evidence ",
        instr=" ADDIN ZOTERO_ITEM CSL_CITATION {} ",
        visible="(Smith and Jones, 2023)",
        suffix=" supports this.",
    )
    z_doc.add_heading("References", level=1)
    rp = z_doc.add_paragraph()
    rp.add_run("Smith, A. and Jones, B. (2023) 'Urban policy', ")
    rr = rp.add_run("Transport Policy")
    rr.italic = True
    rp.add_run(", 12(1), pp. 1-10. Available at: doi:10.1000/z1.")
    z_path = tmp_path / "zotero.docx"
    z_doc.save(str(z_path))
    z_orig_bytes = z_path.read_bytes()

    r_z_def = convert(z_path, target_style="apa7", output_docx=out_refused)
    assert r_z_def.verdict == "refused"
    assert r_z_def.issues[0].code == "citation-manager-fields-refused"
    assert not out_refused.exists()

    z_out = tmp_path / "zotero-flattened-apa7.docx"
    r_z_flat = convert(
        z_path,
        target_style="apa7",
        output_docx=z_out,
        allow_flatten_fields=True,
    )
    assert r_z_flat.verdict == "needs_input"  # notes that Zotero fields were flattened on the copy
    assert r_z_flat.citations_converted == 1
    assert z_path.read_bytes() == z_orig_bytes
    assert z_out.is_file()
    snap_flat = read_docx(z_out)
    assert "(Smith & Jones, 2023)" in snap_flat.body_paragraphs[0].text
    assert snap_flat.third_party_citation_fields == ()


# ---------------------------------------------------------------------------
# 4. Flag-and-Leave-Untouched Rules
# ---------------------------------------------------------------------------


def test_convert_flags_and_leaves_untouched_partial_ambiguous_orphan_etal_and_unparsed(
    tmp_path: Path,
) -> None:
    # A. Partial multi-citation cluster, ambiguous Smith 2020, orphan APA et al., and unparsed ref line
    draft = TextDraftInput(
        body=(
            "Resolved single works (Taylor & Wu, 2022). "
            "Partial cluster stays untouched (Taylor & Wu, 2022; Ghost, 2099). "
            "Ambiguous citation stays untouched (Smith, 2020). "
            "Orphan APA et al. cannot expand safely (Orphan et al., 2021)."
        ),
        references=(
            "Smith, A. (2020). First study. Journal of A, 1(1), 1\u20135.\n"
            "Smith, A. (2020). Second study. Journal of B, 2(1), 6\u201310.\n"
            "Taylor, R., & Wu, L. (2022). Clean study. Journal of C, 3(2), 11\u201320.\n"
            "Malformed unparsed line without date or structure"
        ),
    )
    rep = convert(draft, target_style="harvard_ctr", source_style="apa7")
    assert rep.verdict == "needs_input"
    assert rep.prose_words_changed == 0
    assert rep.citations_converted == 1
    assert rep.citations_unchanged_for_review == 3
    assert rep.references_converted == 3
    assert rep.references_unchanged_for_review == 1

    codes = {i.code for i in rep.issues}
    assert "partial-cluster-unresolved" in codes
    assert "ambiguous-reference-link" in codes
    assert "ambiguous-et-al-expansion" in codes
    assert "unparsed-reference" in codes

    # Verify exact text preservation on every flagged item!
    assert "(Taylor and Wu, 2022)" in rep.converted_text
    assert "(Taylor & Wu, 2022; Ghost, 2099)" in rep.converted_text
    assert "(Smith, 2020)" in rep.converted_text
    assert "(Orphan et al., 2021)" in rep.converted_text
    assert "Malformed unparsed line without date or structure" in rep.converted_text

    # B. Visible-vs-field mismatch on native Word CITATION field -> untouched & flagged
    mm_doc = Document()
    _add_complex_field_paragraph(
        mm_doc,
        prefix="Conflicting field ",
        instr=" CITATION Smi2020 \\l 2057 ",
        visible="(Smith and Jones, 2023)",
        suffix=" must stay untouched.",
    )
    mm_doc.add_heading("References", level=1)
    rp = mm_doc.add_paragraph()
    rp.add_run("Smith, A. and Jones, B. (2023) 'Urban policy', ")
    rr = rp.add_run("Transport Policy")
    rr.italic = True
    rp.add_run(", 12(1), pp. 1-10.")
    mm_path = tmp_path / "mismatch.docx"
    mm_doc.save(str(mm_path))

    mm_out = tmp_path / "mismatch-apa7.docx"
    rep_mm = convert(mm_path, target_style="apa7", output_docx=mm_out)
    assert rep_mm.verdict == "needs_input"
    assert "citation-field-mismatch" in {i.code for i in rep_mm.issues}
    assert rep_mm.citations_unchanged_for_review == 1
    assert "(Smith and Jones, 2023)" in read_docx(mm_out).body_paragraphs[0].text


# ---------------------------------------------------------------------------
# 5. Adversarial Linear-Time Regex Timing (Zero ReDoS)
# ---------------------------------------------------------------------------


def test_parser_and_convert_regexes_linear_time_on_adversarial_inputs() -> None:
    harvard = HarvardCtrPlugin()
    apa = Apa7Plugin()

    adversarial_cit = (
        "("
        + "Smith and " * 2000
        + "2020"
        + ") "
        + '"'
        + ("a" * 10000)
        + " (Smith, 2020) "
        + " ("
        + "pp. " * 2000
        + ")"
        + " ["
        + "1, " * 2000
        + "a]"
    )
    adversarial_ref = (
        "Smith, A. " + ", B." * 800 + " (2020) '" + "word " * 1500 + " Available at: " + "x" * 5000
    )

    t0 = time.process_time()
    harvard.parse_citations(adversarial_cit)
    apa.parse_citations(adversarial_cit)
    harvard.parse_references([adversarial_ref])
    apa.parse_references([adversarial_ref])
    elapsed = time.process_time() - t0
    assert elapsed < 2.0, f"Adversarial parser input took {elapsed:.3f}s (expected < 2.0s)"


# ---------------------------------------------------------------------------
# 6. Rematch 1 Regression Tests (Parser, Track Changes, Appendix Tables, O(n))
# ---------------------------------------------------------------------------


def test_narrative_tail_case_sensitive_org_abbr_and_collapsed_apa_years() -> None:
    # Case 1: "Research (Smith, 2020) shows growth." parses as parenthetical (Smith, 2020)
    rep1 = convert(
        TextDraftInput(
            body="Research (Smith, 2020) shows growth.",
            references="Smith, A. (2020) 'Growth study', Policy Review, 10(1), pp. 1-10.",
        ),
        target_style="apa7",
    )
    assert rep1.verdict == "ready", rep1.summary
    assert rep1.citations_converted == 1
    assert "Research (Smith, 2020) shows growth." in rep1.converted_text

    # Case 2: "Brown (Smith, 2020) argues this." with separate Brown 2020 and Smith 2020 refs
    # MUST link (Smith, 2020) to Smith's source — NEVER rewrite to "Brown (2020)"!
    rep2 = convert(
        TextDraftInput(
            body="Brown (Smith, 2020) argues this.",
            references=(
                "Brown, K. (2020) 'Brown study', Transport Policy, 5(1), pp. 1-5.\n"
                "Smith, A. (2020) 'Smith study', Policy Review, 10(2), pp. 11-20."
            ),
        ),
        target_style="apa7",
    )
    assert rep2.verdict == "ready", rep2.summary
    assert rep2.citations_converted == 1
    assert "Brown (Smith, 2020) argues this." in rep2.converted_text
    assert "Brown (2020)" not in rep2.converted_text

    # Case 3: "Prose (Smith, 2020, 2021) confirms this." (APA -> Harvard CTR)
    # MUST convert BOTH collapsed years cleanly to "(Smith, 2020; Smith, 2021)" with citations_converted == 1!
    rep3 = convert(
        TextDraftInput(
            body="Prose (Smith, 2020, 2021) confirms this.",
            references=(
                "Smith, A. (2020). First study. Policy Review, 10(1), 1\u201310.\n"
                "Smith, A. (2021). Second study. Policy Review, 11(1), 11\u201320."
            ),
        ),
        target_style="harvard_ctr",
        source_style="apa7",
    )
    assert rep3.verdict == "ready", rep3.summary
    assert rep3.citations_converted == 1
    assert "Prose (Smith, 2020; 2021) confirms this." in rep3.converted_text

    # Case 4: Genuine ALL-CAPS org abbreviation narrative mention still parses cleanly
    apa = Apa7Plugin()
    org_cands = apa.parse_citations("World Health Organization (WHO, 2020) reported gains.")
    assert len(org_cands) == 1
    assert org_cands[0].cluster is not None
    assert org_cands[0].cluster.form == "narrative"
    assert org_cands[0].raw_text == "World Health Organization (WHO, 2020)"


def test_convert_refuses_movefrom_moveto_rprchange_and_header_tracked_changes(
    tmp_path: Path,
) -> None:
    base = _save_clean_harvard_docx(tmp_path / "base-tc.docx")
    out_never = tmp_path / "never-written-tc.docx"

    # 1. w:moveFrom / w:moveTo
    doc_mv = Document(str(base))
    doc_mv.paragraphs[1]._p.append(
        parse_xml(
            f'<w:moveFrom {nsdecls("w")} w:id="2" w:author="Editor" w:date="2025-01-01T00:00:00Z">'
            "<w:r><w:t>moved</w:t></w:r></w:moveFrom>"
        )
    )
    mv_path = tmp_path / "move.docx"
    doc_mv.save(str(mv_path))
    r_mv = convert(mv_path, target_style="apa7", output_docx=out_never)
    assert r_mv.verdict == "refused" and r_mv.issues[0].code == "tracked-changes-refused"
    assert not out_never.exists()

    # 2. w:rPrChange inside w:rPr
    doc_rpr = Document(str(base))
    rpr_run = doc_rpr.paragraphs[1].runs[0]._r
    rpr = rpr_run.find(qn("w:rPr"))
    if rpr is None:
        rpr = OxmlElement("w:rPr")
        rpr_run.insert(0, rpr)
    rpr.append(
        parse_xml(
            f'<w:rPrChange {nsdecls("w")} w:id="3" w:author="Editor" w:date="2025-01-01T00:00:00Z">'
            "<w:rPr><w:b/></w:rPr></w:rPrChange>"
        )
    )
    rpr_path = tmp_path / "rprchange.docx"
    doc_rpr.save(str(rpr_path))
    r_rpr = convert(rpr_path, target_style="apa7", output_docx=out_never)
    assert r_rpr.verdict == "refused" and r_rpr.issues[0].code == "tracked-changes-refused"
    assert not out_never.exists()

    # 3. <w:ins> inside word/header1.xml
    hdr_xml = (
        f"<w:hdr {nsdecls('w')}><w:p>"
        '<w:ins w:id="4" w:author="Editor" w:date="2025-01-01T00:00:00Z">'
        "<w:r><w:t>Header tracked edit</w:t></w:r></w:ins>"
        "</w:p></w:hdr>"
    ).encode()
    hdr_path = _inject_zip_member(base, tmp_path / "hdr-tc.docx", "word/header1.xml", hdr_xml)
    r_hdr = convert(hdr_path, target_style="apa7", output_docx=out_never)
    assert r_hdr.verdict == "refused" and r_hdr.issues[0].code == "tracked-changes-refused"
    assert not out_never.exists()


def test_convert_preserves_appendix_tables_untouched_while_converting_body_tables(
    tmp_path: Path,
) -> None:
    doc = Document()
    doc.add_paragraph("Body introduction (Smith and Jones, 2023).")

    # Body table BEFORE References -> MUST be converted!
    body_tbl = doc.add_table(rows=1, cols=2)
    body_tbl.cell(0, 0).text = "Study"
    body_tbl.cell(0, 1).text = "Core evidence (Smith and Jones, 2023)."

    doc.add_heading("References", level=1)
    rp = doc.add_paragraph()
    rp.add_run("Smith, A. and Jones, B. (2023) 'Urban policy', ")
    rr = rp.add_run("Transport Policy")
    rr.italic = True
    rp.add_run(", 12(2), pp. 10-20. Available at: doi:10.1000/tbl1.")

    # Appendix A + Appendix table AFTER References -> MUST stay byte-for-byte unchanged!
    doc.add_paragraph("Appendix A: Raw Coding Matrix")
    app_tbl = doc.add_table(rows=1, cols=2)
    app_tbl.cell(0, 0).text = "Raw note"
    app_tbl.cell(0, 1).text = "Keep raw verbatim (Smith and Jones, 2023)."

    src = tmp_path / "with-tables.docx"
    out = tmp_path / "with-tables-apa7.docx"
    doc.save(str(src))

    rep = convert(src, target_style="apa7", output_docx=out)
    assert rep.verdict == "ready", rep.summary
    assert rep.citations_converted == 2  # body paragraph + body table ONLY

    out_doc = Document(str(out))
    assert out_doc.tables[0].cell(0, 1).text == "Core evidence (Smith & Jones, 2023)."
    assert out_doc.tables[1].cell(0, 1).text == "Keep raw verbatim (Smith and Jones, 2023)."


def test_auto_detect_apa_narrative_and_with_parenthetical_amp_and_prose_guards() -> None:
    # Valid APA 7th: parenthetical '&' + narrative 'and' auto-detects as apa7!
    valid_apa = TextDraftInput(
        body=(
            "Recent evidence (Smith & Jones, 2023) and Brown and Lee (2022) discuss this. "
            "The report is (in press) and details are (forthcoming) soon. "
            "Study (in press) and Research (forthcoming) are non-citation labels."
        ),
        references=(
            "Brown, K., & Lee, M. (2022). Bus lanes. Transport Studies, 10(1), 1\u201310.\n"
            "Smith, A., & Jones, B. (2023). Rail access. Transport Policy, 12(2), 11\u201320."
        ),
    )
    rep = convert(valid_apa, target_style="harvard_ctr", source_style="auto")
    assert rep.verdict == "ready", rep.summary
    assert rep.source_style_id == "apa7"
    assert rep.citations_converted == 2
    assert "(Smith and Jones, 2023) and Brown and Lee (2022) discuss this." in rep.converted_text
    assert "The report is (in press) and details are (forthcoming) soon." in rep.converted_text
    assert (
        "Study (in press) and Research (forthcoming) are non-citation labels." in rep.converted_text
    )

    # Invalid mixed: APA parenthetical '&' in body vs Harvard References -> refused as mixed-source-style!
    mixed_body_refs = TextDraftInput(
        body="Recent evidence (Smith & Jones, 2023) and Brown and Lee (2022) discuss this.",
        references=(
            "Brown, K. and Lee, M. (2022) 'Bus lanes', Transport Studies, 10(1), pp. 1-10.\n"
            "Smith, A. and Jones, B. (2023) 'Rail access', Transport Policy, 12(2), pp. 11-20."
        ),
    )
    rep_mix = convert(mixed_body_refs, target_style="harvard_ctr", source_style="auto")
    assert rep_mix.verdict == "refused"
    assert rep_mix.issues[0].code == "mixed-source-style"

    # Invalid narrative '&' mixed with Harvard parenthetical -> refused as mixed-source-style!
    mixed_narr_amp = TextDraftInput(
        body="Brown & Lee (2022) and later evidence (Smith and Jones, 2023) conflict.",
        references=(
            "Brown, K. and Lee, M. (2022) 'Bus lanes', Transport Studies, 10(1), pp. 1-10.\n"
            "Smith, A. and Jones, B. (2023) 'Rail access', Transport Policy, 12(2), pp. 11-20."
        ),
    )
    rep_na = convert(mixed_narr_amp, target_style="apa7", source_style="auto")
    assert rep_na.verdict == "refused"
    assert rep_na.issues[0].code == "mixed-source-style"


def test_linear_time_quote_bisect_sentence_split_span_replace_and_field_flatten(
    tmp_path: Path,
) -> None:
    from camp_cite._docx_runs import flatten_third_party_fields_in_paragraph
    from camp_cite.docx_io import (
        DocxSpanReplacement,
        _apply_span_replacements_to_paragraph,
        _is_third_party_field_instr,
    )
    from camp_cite.model import TextRun
    from camp_cite.styles._parse_common import (
        find_double_quoted_spans,
        is_strictly_inside_quotes,
        split_reference_sentences,
    )

    # 1. O(log Q) quote span lookup with 4,000 quoted spans + citations
    chunk = '"quoted (Smith, 2020)" outside (Smith, 2020) '
    big_quoted = chunk * 4000
    t0 = time.process_time()
    q_spans = find_double_quoted_spans(big_quoted)
    assert len(q_spans) == 4000
    for q_start, q_end in q_spans:
        assert is_strictly_inside_quotes(q_start + 2, q_end - 1, q_spans) is True
    assert time.process_time() - t0 < 2.5

    # 2. O(n) split_reference_sentences on "A. " * 16000
    t1 = time.process_time()
    sents = split_reference_sentences("A. " * 16000)
    assert len(sents) == 1
    assert time.process_time() - t1 < 2.5

    # 3. O(N) _apply_span_replacements_to_paragraph on 2,000 repeated citations
    doc = Document()
    cit = "(Smith and Jones, 2023)"
    rep_str = "(Smith & Jones, 2023)"
    body_para = doc.add_paragraph((cit + " ") * 2000)
    step = len(cit) + 1
    reps = [
        DocxSpanReplacement(
            start=i * step,
            end=i * step + len(cit),
            expected_text=cit,
            replacement_runs=(TextRun(rep_str),),
        )
        for i in range(2000)
    ]
    t2 = time.process_time()
    applied = _apply_span_replacements_to_paragraph(body_para._p, body_para, reps)
    elapsed_rep = time.process_time() - t2
    assert applied == 2000
    assert elapsed_rep < 2.5, f"2,000 span replacements took {elapsed_rep:.3f}s"
    assert body_para.text.startswith(rep_str)
    assert cit not in body_para.text

    # 4. O(N) flatten_third_party_fields_in_paragraph on 5,000 unclosed begin runs
    doc_f = Document()
    fp = doc_f.add_paragraph()
    for _ in range(5000):
        r = OxmlElement("w:r")
        fc = OxmlElement("w:fldChar")
        fc.set(qn("w:fldCharType"), "begin")
        r.append(fc)
        fp._p.append(r)
    t3 = time.process_time()
    flatten_third_party_fields_in_paragraph(fp._p, is_third_party_instr=_is_third_party_field_instr)
    elapsed_flat = time.process_time() - t3
    assert elapsed_flat < 2.0, f"5,000 unclosed begins took {elapsed_flat:.3f}s"

    # 5. XXE in .rels is refused cleanly before python-docx touches the archive
    clean = _save_clean_harvard_docx(tmp_path / "clean-rels.docx")
    xxe_rels = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY x "y">]><Relationships/>'
    bad_rels = _inject_zip_member(
        clean, tmp_path / "xxe-rels.docx", "word/_rels/document.xml.rels", xxe_rels
    )
    r_xxe = convert(bad_rels, target_style="apa7")
    assert r_xxe.verdict == "refused" and r_xxe.issues[0].code == "unsafe-xml"


def test_convert_apa7_to_harvard_normalizes_locators_and_warns_on_original_date() -> None:
    from camp_cite.pages import format_locator, parse_locator

    # Unit checks for format_locator normalizing known non-page kinds
    assert format_locator(parse_locator("Chapter 3")) == "ch. 3"
    assert format_locator(parse_locator("Chapters 3\u20134")) == "chs. 3-4"
    assert format_locator(parse_locator("Section 2.1")) == "sec. 2.1"
    assert format_locator(parse_locator("Paragraph 4")) == "para. 4"
    assert format_locator(parse_locator("Figure 2")) == "fig. 2"
    assert format_locator(parse_locator("Table 1")) == "tab. 1"
    assert format_locator(parse_locator("line 12")) == "l. 12"
    # Unknown / custom kind keeps raw text verbatim
    assert format_locator(parse_locator("Slide 5")) == "Slide 5"
    assert format_locator(parse_locator("art. 5")) == "art. 5"

    # End-to-end APA 7th -> Harvard CTR convert(): locators convert and original_date warns honestly
    apa_draft = (
        "Coastal policy draws on earlier models (Smith, 2020, Chapter 3) "
        "and methodological notes (Smith, 2020, Section 2.1) "
        "as well as classical theory (Freud, 1908/2021).\n\n"
        "References\n\n"
        "Freud, S. (2021). Classic essays. Academic Press. (Original work published 1908)\n"
        "Smith, A. (2020). Estuary resilience. Marine Press."
    )
    report = convert(apa_draft, target_style="harvard_ctr", source_style="apa7")
    assert report.verdict == "needs_input"
    assert "(Smith, 2020, ch. 3)" in report.converted_text
    assert "(Smith, 2020, s. 2.1)" in report.converted_text
    assert "Chapter 3" not in report.converted_text
    assert "Section 2.1" not in report.converted_text
    assert any("1908" in note for note in report.before_you_submit)
    assert any(issue.code == "original-date-omitted" for issue in report.issues)


def test_convert_legal_cases_and_statutes_all_six_directed_pairs() -> None:
    # Negative guard: ordinary book with "Act" and year before publisher is NOT a statute chapter ref
    from camp_cite._legal_detect import is_statute_chapter_ref, parse_neutral_case_ref
    from camp_cite.model import CitationCluster, CitationItem, PartialDate, SourceCard, SourceType
    from camp_cite.pages import parse_locator

    assert is_statute_chapter_ref("Equality Act 2010, c. 15.") is True
    assert is_statute_chapter_ref("The Climate Act 2020, Routledge.") is False
    assert (
        parse_neutral_case_ref(
            "R (Miller) v Prime Minister, [2020] UKSC 12.", 0, require_quoted=True
        )
        is None
    )
    assert (
        parse_neutral_case_ref(
            "'R (Miller) v Prime Minister' Supreme Court, [2020] UKSC 12.",
            0,
            require_quoted=False,
        )
        is None
    )
    assert (
        parse_neutral_case_ref(
            "R (Miller) v Prime Minister, [2020] UKSC 12, vol. 1.",
            0,
            require_quoted=False,
        )
        is None
    )

    uk_case = SourceCard(
        source_id="leg_case",
        source_type=SourceType.CASE_LAW,
        title="R (Miller) v Prime Minister",
        legal_citation="[2020] UKSC 12",
        court="Supreme Court",
        jurisdiction="UK",
        published_date=PartialDate(year=2020),
    )
    uk_statute = SourceCard(
        source_id="leg_stat",
        source_type=SourceType.LEGISLATION,
        title="Equality Act 2010",
        legal_citation="c. 15",
        jurisdiction="UK",
        published_date=PartialDate(year=2010),
    )
    styles = ("harvard_ctr", "harvard_au", "apa7")
    for src in styles:
        plugin = get_style(src)
        plan = plugin.plan_document((uk_case, uk_statute))
        c_case = plugin.render_cluster(
            CitationCluster(
                "lc1", "parenthetical", (CitationItem("leg_case", parse_locator("para. 15")),), 0
            ),
            plan,
        )
        c_stat = plugin.render_cluster(
            CitationCluster(
                "ls1", "parenthetical", (CitationItem("leg_stat", parse_locator("s. 4(2)")),), 1
            ),
            plan,
        )
        bib = plugin.render_bibliography(plan)
        draft = TextDraftInput(
            body=f"Ruling {c_case.inline_text} and rule {c_stat.inline_text}.",
            references="\n".join(e.text for e in bib),
        )
        for tgt in styles:
            if tgt == src:
                continue
            rep = convert(draft, target_style=tgt, source_style=src)
            assert rep.verdict != "refused", f"{src}->{tgt}: {rep.issues}"
            assert rep.citations_converted == 2, f"{src}->{tgt}: {rep.issues}"
            assert "s. 4(2)" in rep.converted_text
            assert "para. 15" in rep.converted_text


def test_docx_io_resets_inherited_base_rpr_and_skips_control_only_replacements(
    tmp_path: Path,
) -> None:
    from docx.text.run import Run
    from lxml import etree

    from camp_cite._docx_runs import _make_styled_run_element
    from camp_cite.docx_io import (
        DocxConvertedReference,
        DocxSpanReplacement,
        _apply_span_replacements_to_paragraph,
        convert_docx_copy,
        write_references_docx,
    )
    from camp_cite.model import ReferenceEntry, TextRun

    doc = Document()
    para = doc.add_paragraph()
    w_ns = nsdecls("w")

    for vert_val in ("subscript", "superscript", "baseline", "custom"):
        base_rpr = parse_xml(
            f"<w:rPr {w_ns}>"
            '<w:rStyle w:val="Hyperlink"/>'
            '<w:rFonts w:ascii="Georgia" w:hAnsi="Georgia"/>'
            "<w:b/>"
            "<w:i/>"
            "<w:smallCaps/>"
            '<w:color w:val="0563C1"/>'
            '<w:sz w:val="22"/>'
            '<w:szCs w:val="22"/>'
            '<w:highlight w:val="yellow"/>'
            '<w:u w:val="single"/>'
            f'<w:vertAlign w:val="{vert_val}"/>'
            '<w:lang w:val="en-GB"/>'
            "</w:rPr>"
        )
        r_el = _make_styled_run_element(
            " (Smith, 2024)",
            base_rpr=base_rpr,
            italic=False,
            bold=False,
            superscript=False,
            small_caps=False,
            parent_para=para,
            oxml_element=OxmlElement,
            run_cls=Run,
        )
        rpr = r_el.find(qn("w:rPr"))
        assert rpr is not None
        assert rpr.find(qn("w:rStyle")) is None
        assert rpr.find(qn("w:u")) is None
        assert rpr.find(qn("w:color")) is None
        assert rpr.find(qn("w:highlight")) is None
        assert rpr.find(qn("w:vertAlign")) is None
        assert rpr.find(qn("w:rFonts")).get(qn("w:ascii")) == "Georgia"
        assert rpr.find(qn("w:sz")).get(qn("w:val")) == "22"
        assert rpr.find(qn("w:szCs")).get(qn("w:val")) == "22"
        assert rpr.find(qn("w:lang")).get(qn("w:val")) == "en-GB"
        assert r_el.find(qn("w:t")).get("{http://www.w3.org/XML/1998/namespace}space") == "preserve"

        sup_el = _make_styled_run_element(
            "2",
            base_rpr=base_rpr,
            italic=False,
            bold=False,
            superscript=True,
            small_caps=False,
            parent_para=para,
            oxml_element=OxmlElement,
            run_cls=Run,
        )
        assert sup_el.find(qn("w:rPr")).find(qn("w:vertAlign")).get(qn("w:val")) == "superscript"

    repl_para = doc.add_paragraph("Keep (old) end.")
    applied = _apply_span_replacements_to_paragraph(
        repl_para._p,
        repl_para,
        [
            DocxSpanReplacement(
                start=5,
                end=10,
                expected_text="(old)",
                replacement_runs=(
                    TextRun("\u202e\x00\U000e0001"),
                    TextRun("(new\u202e)"),
                    TextRun("\x07\u2066"),
                ),
            )
        ],
    )
    assert applied == 1
    assert repl_para.text == "Keep (new) end."
    assert all(
        (t.text or "") != "" for r in repl_para._p.findall(qn("w:r")) for t in r.findall(qn("w:t"))
    )
    assert "\x00" not in repl_para._p.xml and "\u202e" not in repl_para._p.xml

    src_doc = Document()
    body_p = src_doc.add_paragraph()
    untouched_run = body_p.add_run("Before ")
    untouched_run.font.underline = True
    cite_run = body_p.add_run("(Smith and Jones, 2023)")
    cite_rpr = cite_run._r.get_or_add_rPr()
    cite_rpr.append(parse_xml(f'<w:rStyle {w_ns} w:val="Hyperlink"/>'))
    cite_rpr.append(parse_xml(f'<w:color {w_ns} w:val="0563C1"/>'))
    cite_rpr.append(parse_xml(f'<w:highlight {w_ns} w:val="yellow"/>'))
    cite_rpr.append(parse_xml(f'<w:u {w_ns} w:val="single"/>'))
    cite_rpr.append(parse_xml(f'<w:vertAlign {w_ns} w:val="subscript"/>'))
    body_p.add_run(" after.")
    src_doc.add_heading("References", level=1)
    ref_p = src_doc.add_paragraph()
    orig_ref_run = ref_p.add_run("Old ref")
    orig_ref_rpr = orig_ref_run._r.get_or_add_rPr()
    orig_ref_rpr.append(parse_xml(f'<w:rFonts {w_ns} w:ascii="Georgia" w:hAnsi="Georgia"/>'))
    orig_ref_rpr.append(parse_xml(f'<w:color {w_ns} w:val="0563C1"/>'))
    orig_ref_rpr.append(parse_xml(f'<w:highlight {w_ns} w:val="yellow"/>'))
    orig_ref_rpr.append(parse_xml(f'<w:u {w_ns} w:val="single"/>'))
    orig_ref_rpr.append(parse_xml(f'<w:vertAlign {w_ns} w:val="subscript"/>'))
    src_path = tmp_path / "bleed-src.docx"
    src_doc.save(str(src_path))

    for style_id, expected_after in (
        ("harvard_ctr", "120"),
        ("apa7", "0"),
        ("harvard_au", "120"),
    ):
        plugin = get_style(style_id)
        layout = plugin.metadata.bibliography_layout
        out_conv = tmp_path / f"bleed-{style_id}.docx"
        convert_docx_copy(
            src_path,
            out_conv,
            body_replacements={
                0: [
                    DocxSpanReplacement(
                        start=7,
                        end=30,
                        expected_text="(Smith and Jones, 2023)",
                        replacement_runs=(
                            TextRun("\u202e\x00"),
                            TextRun("(Smith & Jones, 2023)"),
                        ),
                    )
                ]
            },
            converted_references=[
                DocxConvertedReference(
                    text="Smith, A. (2024) 'How to dig and Confirm', Journal, 1(1), pp. 1-2. https://example.org/private/dig/Confirm",
                    runs=(
                        TextRun("Smith, A. (2024) 'How to dig and Confirm', "),
                        TextRun("Journal", italic=True),
                        TextRun(", 1(1), pp. 1-2. https://example.org/private/dig/Confirm"),
                    ),
                )
            ],
            target_layout=layout,
        )
        assert OpenXmlValidator().validate(str(out_conv)).is_valid
        with zipfile.ZipFile(out_conv) as zf:
            root = etree.fromstring(zf.read("word/document.xml"))
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        assert root.findall(".//w:hyperlink", ns) == []
        conv_body_p = root.findall(".//w:body/w:p", ns)[0]
        replaced_r = next(
            r
            for r in conv_body_p.findall("w:r", ns)
            if "(Smith & Jones, 2023)" in "".join(t.text or "" for t in r.findall("w:t", ns))
        )
        rpr_el = replaced_r.find("w:rPr", ns)
        assert rpr_el.find("w:rStyle", ns) is None
        assert rpr_el.find("w:color", ns) is None
        assert rpr_el.find("w:highlight", ns) is None
        assert rpr_el.find("w:u", ns) is None
        assert rpr_el.find("w:vertAlign", ns) is None

        before_r = next(
            r
            for r in conv_body_p.findall("w:r", ns)
            if "Before " in "".join(t.text or "" for t in r.findall("w:t", ns))
        )
        assert before_r.find("w:rPr/w:u", ns) is not None

        conv_ref_p = root.findall(".//w:body/w:p", ns)[2]
        assert conv_ref_p.find("w:pPr/w:spacing", ns).get(qn("w:after")) == expected_after
        assert conv_ref_p.find("w:pPr/w:ind", ns).get(qn("w:left")) == "720"
        assert conv_ref_p.find("w:pPr/w:ind", ns).get(qn("w:hanging")) == "720"
        ref_rpr = conv_ref_p.find("w:r/w:rPr", ns)
        assert ref_rpr.find("w:rFonts", ns).get(qn("w:ascii")) == "Georgia"
        assert ref_rpr.find("w:color", ns) is None
        assert ref_rpr.find("w:highlight", ns) is None
        assert ref_rpr.find("w:u", ns) is None
        assert ref_rpr.find("w:vertAlign", ns) is None

        standalone_out = tmp_path / f"standalone-{style_id}.docx"
        write_references_docx(
            [
                ReferenceEntry(
                    source_id="s1",
                    text="Smith, A. (2024) 'How to dig and Confirm', Journal. https://example.org/private/dig/Confirm",
                    runs=(
                        TextRun("\u202e\x00"),
                        TextRun("Smith, A. (2024) 'How to dig and Confirm', "),
                        TextRun("Journal", italic=True),
                        TextRun(". https://example.org/private/dig/Confirm"),
                    ),
                )
            ],
            standalone_out,
            layout=layout,
            style_display_name=plugin.metadata.display_name,
        )
        assert OpenXmlValidator().validate(str(standalone_out)).is_valid
        with zipfile.ZipFile(standalone_out) as zf:
            s_root = etree.fromstring(zf.read("word/document.xml"))
        assert s_root.findall(".//w:hyperlink", ns) == []
        s_ref_p = s_root.findall(".//w:body/w:p", ns)[1]
        assert s_ref_p.find("w:pPr/w:spacing", ns).get(qn("w:after")) == expected_after
        assert s_ref_p.find("w:pPr/w:ind", ns).get(qn("w:left")) == "720"
        assert s_ref_p.find("w:pPr/w:ind", ns).get(qn("w:hanging")) == "720"
        assert all(
            (t.text or "") != "" for r in s_ref_p.findall("w:r", ns) for t in r.findall("w:t", ns)
        )
        s_text = "".join(t.text or "" for t in s_ref_p.findall(".//w:t", ns))
        assert "dig" in s_text and "Confirm" in s_text
        assert "private/dig/Confirm" in s_text
        assert "\x00" not in s_text and "\u202e" not in s_text
