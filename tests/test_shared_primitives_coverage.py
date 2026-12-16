"""Focused unit tests for surviving shared primitives: docx_primitives, camp_cite harvard_ctr runs, textutil, draft_from_review, files."""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from helpers import ESSAY, open_sequence

from camp_cite.styles import harvard_ctr as harvard_runs
from essay_writer.citations import textutil
from essay_writer.word import docx_primitives, draft_from_review
from essay_writer.workspace import files
from essay_writer.workspace.paths import essay_dir, kb1_module_dir, uploads_dir, work_dir


def _append_field(para, instr: str, visible: str) -> None:
    for kind, text in (("begin", None), (None, instr), ("separate", None)):
        el = OxmlElement("w:fldChar" if kind else "w:instrText")
        el.set(qn("w:fldCharType" if kind else "xml:space"), kind or "preserve")
        if text is not None:
            el.text = text
        para.add_run()._r.append(el)
    para.add_run(visible)
    end_el = OxmlElement("w:fldChar")
    end_el.set(qn("w:fldCharType"), "end")
    para.add_run()._r.append(end_el)


def test_docx_primitives_extract_body_and_rewrite_token(tmp_path: Path) -> None:
    """extract_docx_body strips cover/revisions/citations/references; rewrite_docx_token rewrites all stories."""
    doc = Document()
    doc.add_paragraph("Cover Title")
    doc.add_paragraph(f"Sequence {ESSAY}-1")
    doc.add_paragraph("Word count: 12")
    doc.add_page_break()
    doc.add_heading("Introduction", level=1)
    p = doc.add_paragraph()
    p.add_run("Corridor throughput rose ")
    _append_field(p, ' CITATION "S1" \\p "" ', "(Smith, 2020)")
    p.add_run(" and ")
    _append_field(p, " PAGE ", "3")
    p._p.append(
        parse_xml(
            f"<w:del {nsdecls('w')} w:id='1' w:author='x'><w:r><w:delText>removed</w:delText></w:r></w:del>"
        )
    )
    p._p.append(
        parse_xml(
            f"<w:moveFrom {nsdecls('w')} w:id='2' w:author='x'><w:r><w:t>moved</w:t></w:r></w:moveFrom>"
        )
    )
    p._p.append(
        parse_xml(
            "<mc:AlternateContent "
            'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<mc:Choice Requires='wps'><w:r><w:t></w:t></w:r></mc:Choice>"
            "<mc:Fallback><w:r><w:t>fallback</w:t></w:r></mc:Fallback>"
            "</mc:AlternateContent>"
        )
    )
    doc.add_heading("Analysis", level=1)
    p_split = doc.add_paragraph()
    p_split.add_run(f"Draft ref {ESSAY}")
    p_split.add_run("-1 stays separate from ")
    p_split.add_run(f"{ESSAY}-10.")
    doc.add_heading("References", level=1)
    doc.add_paragraph("Smith, J. (2020) Corridor study.")

    # Header and footer with sequence token + long title property
    section = doc.sections[0]
    section.header.paragraphs[0].text = f"Header {ESSAY}-1"
    section.footer.paragraphs[0].text = f"Footer {ESSAY}-1"
    doc.core_properties.title = f"{ESSAY}-1 " + ("x" * 240)
    doc.core_properties.comments = f"Notes for {ESSAY}-1"

    path = tmp_path / "sample.docx"
    doc.save(path)

    extracted = docx_primitives.extract_docx_body(doc)
    assert "Corridor throughput rose" in extracted.text
    assert "(Smith, 2020)" in extracted.text
    assert "(Smith, 2020)" not in extracted.text_no_citations
    assert "removed" not in extracted.text
    assert "moved" not in extracted.text
    assert "fallback" not in extracted.text
    assert "Smith, J. (2020)" not in extracted.text
    assert len(extracted.sections) == 2

    # Cover without page break (Word count marker triggers cover skip)
    doc_no_break = Document()
    doc_no_break.add_paragraph("Cover Title")
    doc_no_break.add_paragraph("Word count: 4")
    doc_no_break.add_paragraph("Only four body words.")
    no_break_extract = docx_primitives.extract_docx_body(doc_no_break)
    assert no_break_extract.text == "Only four body words."

    # Rewrite token across body, split runs, header, footer, and core properties
    docx_primitives.rewrite_docx_token(path, f"{ESSAY}-1", f"{ESSAY}-200")
    reopened = Document(path)
    joined = "\n".join(para.text for para in reopened.paragraphs)
    assert f"{ESSAY}-200" in joined
    assert f"{ESSAY}-10" in joined
    assert reopened.sections[0].header.paragraphs[0].text == f"Header {ESSAY}-200"
    assert reopened.sections[0].footer.paragraphs[0].text == f"Footer {ESSAY}-200"
    assert len(reopened.core_properties.title) <= docx_primitives.WORD_TITLE_LIMIT
    assert reopened.core_properties.comments == f"Notes for {ESSAY}-200"

    # Corrupt file fails closed silently in rewrite_docx_token
    bad = tmp_path / "bad.docx"
    bad.write_bytes(b"not-a-docx")
    docx_primitives.rewrite_docx_token(bad, f"{ESSAY}-1", f"{ESSAY}-2")


def test_harvard_runs_styles_saved_and_known_reference_lines() -> None:
    """style_reference_line handles books, chapters, journals, reviews, abbreviations, and known sources."""
    assert harvard_runs.style_reference_line("").runs == ()
    assert harvard_runs.runs_for_saved_line("").runs == ()
    assert harvard_runs.mark_span("Line", "   ") is None
    assert harvard_runs.mark_span("Line", "Missing") is None

    # Book chapter with editor
    chap = (
        "Smith, J. (2020) 'Port chokepoints', in Jones, A. (ed.) Maritime Economics. London: Press."
    )
    styled_chap = harvard_runs.style_reference_line(chap)
    assert any(r.italic and "Maritime Economics" in r.text for r in styled_chap.runs)

    # Book with review subtitle and decimal/abbreviation handling
    book = "Smith, J. (2020) Dr. Smith on 2.5 corridors. A review. London: Press."
    styled_book = harvard_runs.style_reference_line(book)
    assert any(r.italic and "A review" in r.text for r in styled_book.runs)

    # Standalone quoted title after year
    standalone = "Smith, J. (2020) 'Coastal policy brief'."
    styled_standalone = harvard_runs.style_reference_line(standalone)
    assert any(r.italic and "Coastal policy brief" in r.text for r in styled_standalone.runs)

    # Known source lookup (container preferred over title; book title when container absent)
    sources = [
        {"title": "Port delays", "container": "Maritime Policy"},
        {"title": "Maritime handbook", "container": ""},
        "ignored-non-mapping",
    ]
    matched_journal = harvard_runs.style_reference_line(
        "Smith, J. (2020) 'Port delays', Maritime Policy, 12(1), pp. 1-9.",
        sources,  # type: ignore[arg-type]
    )
    assert any(r.italic and r.text == "Maritime Policy" for r in matched_journal.runs)

    matched_book = harvard_runs.style_reference_line(
        "Jones, A. (2021) Maritime handbook. Oxford: Press.",
        sources,  # type: ignore[arg-type]
    )
    assert any(r.italic and r.text == "Maritime handbook" for r in matched_book.runs)

    # Unterminated quote after year and plain non-matching text stay roman
    assert harvard_runs.style_reference_line("Smith, J. (2020) 'unclosed").text
    plain = harvard_runs.style_reference_line("Plain line without year")
    assert all(not r.italic for r in plain.runs)


def test_textutil_author_matching_completion_and_stub_lists() -> None:
    """textutil author matching, source completion, stub list removal, word counting, and figure lines."""
    assert textutil.bare_surname("Smith") is True
    assert textutil.bare_surname("Smith, J.") is False
    assert textutil.bare_surname("Smith 2020") is False
    assert textutil.bare_surname("J. Smith") is False

    assert textutil.same_author("Smith", "Smith, J.") is True
    assert textutil.same_author("Smith, J.", "Smith") is True
    assert textutil.same_author("", "Smith") is False
    assert textutil.same_author("Smith, J.", "Jones, A.") is False

    assert textutil.same_author_initials("Smith", "Smith, J.") is True
    assert textutil.same_author_initials("Smith, J.", "Smith, J. A.") is True
    assert textutil.same_author_initials("Smith, J.", "Smith, A.") is False
    assert textutil.same_author_initials("Smith, J.", "Jones, J.") is False
    assert textutil.same_author_initials("Smith, J.", "Smith") is True

    research_by_loc = {
        "uploads/MOD/a.pdf": {
            "id": "src-1",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Corridor study",
            "doi": "10.1000/a",
        }
    }
    completed = textutil.complete_citation_sources(
        [
            {"locator": "uploads/MOD/a.pdf", "author": "Smith"},
            {"id": "src-1", "author": ""},
            {"author": "Smith"},
            {"author": ""},
            "not-a-dict",
        ],
        research_by_loc,
    )
    assert completed[0]["author"] == "Smith, J."
    assert completed[0]["doi"] == "10.1000/a"
    assert completed[1]["title"] == "Corridor study"
    assert completed[2]["author"] == "Smith, J."
    assert completed[4] == "not-a-dict"
    assert textutil.complete_citation_source({"author": "Smith"}, None) == {"author": "Smith"}

    sections = [
        {"heading": "Body", "body": "Main argument."},
        {"heading": "References", "body": "Smith.\n"},
        {"heading": "Bibliography", "body": "Smith, J. (2020) Full line."},
        "non-dict",
    ]
    kept = textutil.without_surname_stub_lists(sections, [{"author": "Smith, J."}, "skip"])
    assert len(kept) == 3
    assert all(not (isinstance(s, dict) and s["heading"] == "References") for s in kept)

    assert textutil.count_words("Alpha beta [@S1].", exclude_citations=True) == 2
    assert textutil.count_words("Alpha beta [@S1].", exclude_citations=False) == 3
    assert (
        textutil.figure_source_line({"author": "Smith, J.", "year": "2020"})
        == "Source: Smith (2020)"
    )
    assert textutil.figure_source_line({"author": "UNCTAD"}) == "Source: UNCTAD"
    assert textutil.figure_source_line({}) is None


def test_draft_from_review_validation_reopens_and_shapes() -> None:
    """draft_from_review validates review lists, reopens, blockers, scheme titles, and notes shapes."""
    assert draft_from_review.reviews_by_paper([])[0] is None
    assert draft_from_review.reviews_by_paper(["bad"])[0] is None
    assert draft_from_review.reviews_by_paper([{"paper_id": "", "markdown": "ok"}])[0] is None
    assert draft_from_review.reviews_by_paper([{"paper_id": "p1", "markdown": " "}])[0] is None
    assert (
        draft_from_review.reviews_by_paper(
            [{"paper_id": "p1", "markdown": "a"}, {"paper_id": "p1", "markdown": "b"}]
        )[0]
        is None
    )

    reviews = [{"paper_id": "p1", "markdown": "Finding one is supported by port data."}]
    # Bad reopens shapes & edge cases
    assert draft_from_review.first_draft_blockers([], reviews, reopens="bad")
    assert draft_from_review.first_draft_blockers(
        [],
        reviews,
        reopens=[
            "bad-item",
            {"paper_id": "", "gap": "g", "passage": "p"},
            {"paper_id": "unknown", "gap": "g", "passage": "p"},
            {"paper_id": "p1", "gap": "", "passage": "p"},
            {"paper_id": "p1", "gap": "port data", "passage": "p"},
            {"paper_id": "p1", "gap": "missing gap", "passage": ""},
            {"paper_id": "p1", "gap": "gap-dup", "passage": "reopened quote"},
            {"paper_id": "p1", "gap": "gap-dup", "passage": "reopened quote"},
        ],
    )
    # Invalid sources and unverified quotes
    issues = draft_from_review.first_draft_blockers(
        [
            "bad-source",  # type: ignore[list-item]
            {"id": ""},
            {"id": "missing-paper", "quote": "q"},
            {"id": "p1", "quote": ""},
            {"id": "p1", "quote": "invented quote"},
        ],
        reviews,
        reopens=[{"paper_id": "p1", "gap": "new gap", "passage": "different passage"}],
    )
    assert any(item["code"] == draft_from_review.INVENT for item in issues)

    # Scheme section titles and notes_shaped
    assert draft_from_review.scheme_section_titles("") == []
    assert draft_from_review.scheme_section_titles(
        "Sections:\n- Introduction\n- Methodology\n- Findings\n\nOther text."
    ) == ["Introduction", "Methodology", "Findings"]
    assert draft_from_review.notes_shaped("") is False
    assert (
        draft_from_review.notes_shaped(
            "Author: Smith\nMethod: Survey\nFindings: Delays rose.\nLimitations: Small sample."
        )
        is True
    )
    assert draft_from_review.notes_shaped("Paper 1: A\nPaper 2: B\n") is True


def test_workspace_files_png_encoding_and_pdf_target_confinement(workspace: Path) -> None:
    """files._encode_png handles all bitmap modes and _resolve_pdf_target enforces confinement."""
    for mode, raw, stride in (
        ("RGB", b"\x00\x01\x02" * 2, 6),
        ("RGBA", b"\x00\x01\x02\xff" * 2, 8),
        ("RGBX", b"\x00\x01\x02\x00" * 2, 8),
        ("L", b"\x10\x20", 2),
    ):
        png = files._encode_png(2, 1, raw, stride, mode)
        assert png.startswith(b"\x89PNG\r\n\x1a\n")
    with pytest.raises(ValueError, match="Unsupported"):
        files._encode_png(1, 1, b"\x00", 1, "CMYK")

    seq = open_sequence()
    up = uploads_dir(seq)
    up.mkdir(parents=True, exist_ok=True)
    txt_file = up / "note.txt"
    txt_file.write_text("plain", encoding="utf-8")
    pdf_file = up / "paper.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n%%EOF\n")
    kb1_dir = kb1_module_dir(seq)
    kb1_dir.mkdir(parents=True, exist_ok=True)
    (kb1_dir / "kb.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    mod_kb1 = essay_dir(seq) / "kb1"
    mod_kb1.mkdir(parents=True, exist_ok=True)
    (mod_kb1 / "m.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    ver_pdf = work_dir(seq) / "output" / "v.pdf"
    ver_pdf.parent.mkdir(parents=True, exist_ok=True)
    ver_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")

    # Reject invalid/cross-essay/missing/non-pdf/symlink targets
    assert files._resolve_page_image_locator(seq, "")[2] is not None
    assert files._resolve_page_image_locator(seq, "bad\x00.pdf")[2] is not None
    assert files._resolve_page_image_locator(seq, "/etc/passwd")[2]["refused"] == "cross-essay"
    assert files._resolve_page_image_locator(seq, "../escape.pdf")[2]["refused"] == "cross-essay"
    assert files._resolve_page_image_locator(seq, ".hidden.pdf")[2] is not None
    assert files._resolve_page_image_locator(seq, "docs/guide.pdf")[2] is not None
    assert files._resolve_page_image_locator(seq, "uploads/only")[2] is not None
    assert (
        files._resolve_page_image_locator(seq, "uploads/OTHER999/a.pdf")[2]["refused"]
        == "cross-essay"
    )
    assert files._resolve_page_image_locator(seq, "kb1/only")[2] is not None
    assert (
        files._resolve_page_image_locator(seq, "kb1/OTHER999/a.pdf")[2]["refused"] == "cross-essay"
    )
    assert files._resolve_page_image_locator(seq, "Essay-writer/short")[2] is not None
    assert (
        files._resolve_page_image_locator(seq, "Essay-writer/OTHER999/kb1/a.pdf")[2]["refused"]
        == "cross-essay"
    )
    assert (
        files._resolve_page_image_locator(seq, f"Essay-writer/{ESSAY}/versions/99/a.pdf")[2][
            "refused"
        ]
        == "cross-essay"
    )
    assert files._resolve_page_image_locator(seq, f"uploads/{ESSAY}/missing.pdf")[2] is not None
    assert files._resolve_page_image_locator(seq, f"uploads/{ESSAY}/note.txt")[2] is not None

    sym = up / "link.pdf"
    sym.symlink_to(pdf_file)
    assert files._resolve_page_image_locator(seq, f"uploads/{ESSAY}/link.pdf")[2] is not None

    # Accept valid kb1, Essay-writer/kb1, Essay-writer/versions/1, and bare filename
    for rel in (
        f"kb1/{ESSAY}/kb.pdf",
        f"Essay-writer/{ESSAY}/kb1/m.pdf",
        f"Essay-writer/{ESSAY}/versions/1/output/v.pdf",
        "paper.pdf",
    ):
        target, stem, err = files._resolve_page_image_locator(seq, rel)
        assert err is None, (rel, err)
        assert target is not None and stem


def test_brief_checks_genre_and_word_rules(workspace: Path) -> None:
    """brief_checks resolves genre, validates report/plan headings, and merges word_rules."""
    del workspace
    from essay_writer.brief import brief_checks

    mod_dir = essay_dir(ESSAY)
    mod_dir.mkdir(parents=True, exist_ok=True)
    (mod_dir / "brief.md").write_text(
        "Genre: report\nQuestion: Evaluate corridor delays.\nWord count: 2,000 words.\n",
        encoding="utf-8",
    )
    seq = open_sequence()
    info = brief_checks.genre_for(seq, {"section_plan": ["Introduction", "Analysis", "Conclusion"]})
    assert info["genre"] == "report"
    assert info["section_plan"] == ["Introduction", "Analysis", "Conclusion"]

    assert (
        brief_checks.check_genre(
            seq,
            {"section_plan": ["Introduction", "Analysis", "Conclusion"]},
            ["Introduction", "Conclusion"],
        )
        is not None
    )
    assert (
        brief_checks.check_genre(
            seq,
            {"section_plan": ["Introduction", "Analysis", "Conclusion"]},
            ["Introduction", "Analysis", "Conclusion"],
        )
        is None
    )
    assert brief_checks.check_genre(seq, {}, ["Introduction", "Conclusion"]) is not None
    assert brief_checks.check_genre(seq, {}, ["Introduction", "Findings", "Conclusion"]) is None

    rules = brief_checks.word_rules_for(seq, {"word_rules": {"exclude_in_text_citations": True}})
    assert rules.get("exclude_in_text_citations") is True

    # Silent module falls back to pack word_rules
    silent_mod = "SIL9001AA"
    silent_dir = essay_dir(silent_mod)
    silent_dir.mkdir(parents=True, exist_ok=True)
    (silent_dir / "brief.md").write_text(f"Module code: {silent_mod}\n", encoding="utf-8")
    silent_seq = open_sequence(silent_mod)
    fallback = brief_checks.word_rules_for(
        silent_seq, {"word_rules": {"limit": 1500, "exclude_in_text_citations": False}}
    )
    assert fallback["limit"] == 1500
    assert fallback["exclude_in_text_citations"] is False


def test_debug_log_helpers_word_trace_and_traced_wrapper(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """debug_log helpers extract ids, trace word steps, wrap exceptions, and write support bundles."""
    del workspace
    from essay_writer.diagnostics import debug_log

    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    seq = open_sequence()

    assert debug_log.call_essay_id({"essay_id": seq}) == seq
    assert debug_log.call_essay_id({}, {"version_id": seq}) == seq
    assert debug_log.call_essay_id({}, [{"essay_id": seq}]) == seq
    assert debug_log.call_essay_id({}, "none") is None
    assert debug_log.pack_log_title({"assessment": "Corridor Report"}) == "Corridor Report"
    assert debug_log.pack_log_title({"title": "Draft"}) == "empty"
    assert debug_log.pack_log_assessment({"assessment": "Corridor Report"}) == "Corridor Report"

    sample_out = tmp_path / "out.docx"
    sample_out.write_bytes(b"docx-bytes")
    debug_log.note_product_trace(
        "render",
        seq,
        stage="compile",
        saved_pack="ok",
        title="Corridor Report",
        cover=["Corridor Report", ESSAY],
        sources_count=3,
        refs_count=3,
        output_path=sample_out,
        refused="none",
        reason="ok",
    )
    debug_log.log_word_step("", seq)
    debug_log.log_word_step("render", "")

    _ok = debug_log.traced("essay_system", lambda x: {"ok": True, "x": x})
    assert _ok(7)["x"] == 7

    def _boom(x: int) -> dict[str, object]:
        raise RuntimeError(f"boom {x}")

    wrapped_boom = debug_log.traced("essay_system", _boom)
    with pytest.raises(RuntimeError, match="boom 1"):
        wrapped_boom(1)

    bundle = debug_log.support_bundle()
    assert bundle["ok"] is True and bundle["wrote"] is True

    # Exercise essay_debug_export manifest/zip/health-ids with a real pack.json and sequence log.
    (work_dir(seq) / "pack.json").write_text('{"essay_id": "' + seq + '"}\n', encoding="utf-8")
    debug_log.note_call(
        "essay_project",
        {"essay_id": seq, "pack_path": f"Essay-writer/{ESSAY}/versions/1/pack.json"},
        result={"ok": True, "essay_id": seq},
    )
    monkeypatch.setattr("essay_writer.diagnostics.redaction.land_sha", lambda: "abcdef123456")
    exported = debug_log.essay_debug_export()
    assert exported["ok"] is True, exported
    assert seq in exported.get("essay_ids", [])


def test_referencing_guide_and_pack_backup_helpers(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """referencing_guide parses handbook variants cleanly; pack_backup collects annotations and reviews."""
    del workspace
    from essay_writer.citations import referencing_guide
    from essay_writer.diagnostics import pack_backup
    from essay_writer.workspace.state import load_state, save_state

    # Referencing guide variants
    missing = referencing_guide.read_handbook(tmp_path / "missing.md")
    assert missing["checked"] is False

    no_endnote = tmp_path / "no-endnote.md"
    no_endnote.write_text("Plain guide without style.\n", encoding="utf-8")
    assert referencing_guide.read_handbook(no_endnote)["endnote"] is None

    csl_file = tmp_path / "harvard.csl"
    csl_file.write_text("<style/>\n", encoding="utf-8")
    with_csl = tmp_path / "with-csl.md"
    with_csl.write_text(
        "EndNote style to select: **Harvard Example**\n- CSL file: harvard.csl\n",
        encoding="utf-8",
    )
    parsed_csl = referencing_guide.read_handbook(with_csl)
    assert parsed_csl["endnote"] == "Harvard Example"
    assert parsed_csl["csl"] == str(csl_file.resolve())

    missing_csl = tmp_path / "missing-csl.md"
    missing_csl.write_text(
        "EndNote style to select: **Harvard Example**\n- CSL file: absent.csl\n",
        encoding="utf-8",
    )
    assert referencing_guide.read_handbook(missing_csl)["csl"] is None

    monkeypatch.setattr(referencing_guide, "handbook_path", lambda: tmp_path / "absent-doc.md")
    packaged = referencing_guide.read_handbook()
    assert packaged["checked"] is True

    # pack_backup annotation fallback + review file collection
    seq = open_sequence()
    reviews_dir = work_dir(seq) / "output" / "reviews"
    reviews_dir.mkdir(parents=True, exist_ok=True)
    (reviews_dir / "paper-1.md").write_text(
        "Critical note.\n\nDetailed findings.\n", encoding="utf-8"
    )
    (reviews_dir / "empty.md").write_text("   \n", encoding="utf-8")
    (reviews_dir / "bad.bin.md").write_bytes(b"\xff\xfe")
    collected_reviews = pack_backup._review_files(seq)
    assert [name for name, _ in collected_reviews] == ["reviews/paper-1.md"]

    state = load_state(seq)
    state["research"] = {
        "summary": {
            "sources": [
                {"id": "p1", "annotation": "Key summary annotation."},
                {"id": "p1", "annotation": "Duplicate skipped."},
                {"id": "", "annotation": "Ignored."},
            ]
        },
        "full": {"sources": [{"id": "p2", "annotation": "Full annotation."}]},
    }
    save_state(seq, state)
    ann = pack_backup._annotation_bytes(seq)
    assert ann is not None and ann[0] == "annotation-report.json"
    assert b"Key summary annotation." in ann[1]
    assert b"Full annotation." in ann[1]


def test_build_status_reply_status_and_process_termination(workspace: Path) -> None:
    """build_status reply_status handles all stage transitions and _terminate_process handles fake procs."""
    del workspace
    import subprocess

    from essay_writer.diagnostics import build_status

    build_status.reset_status()
    try:
        seq = open_sequence()
        assert build_status.reply_status("essay_stage", {}, {"ok": False}) == []
        assert build_status.reply_status("essay_stage", {}, {"ok": True}) == []

        # Preview with mid_started=True starts session
        started = build_status.reply_status(
            "essay_stage",
            {"essay_id": seq, "stage": "annotated-bibliography", "step": "preview"},
            {"ok": True, "mid_started": True},
        )
        assert started

        # Stage 5 draft stored finishes draft step
        finished = build_status.reply_status(
            "essay_stage",
            {"essay_id": seq, "stage": "5", "step": "preview", "look": "Complete first draft."},
            {"ok": True, "stored": True},
        )
        assert finished

        # Critical review preview + save + revise/review completion + generic door
        assert (
            build_status.reply_status(
                "essay_stage",
                {"essay_id": seq, "stage": "critical-review", "step": "preview"},
                {"ok": True, "mid_started": True, "mid_phases": ["open_full"]},
            )
            != []
        )
        assert (
            build_status.reply_status(
                "essay_stage",
                {"essay_id": seq, "stage": "critical-review", "step": "save"},
                {"ok": True, "stored": True},
            )
            is not None
        )
        assert build_status.reply_status(
            "essay_stage",
            {"essay_id": seq, "stage": "5", "step": "preview"},
            {"ok": True, "status": ["Already started."]},
        ) == ["Already started."]
        assert build_status.reply_status(
            "essay_revise",
            {"essay_id": seq},
            {"ok": True, "stored": True, "status": ["Revised cleanly."]},
        ) == ["Revised cleanly."]
        assert (
            build_status.reply_status(
                "essay_review",
                {"essay_id": seq},
                {"ok": True, "stored": True},
            )
            is not None
        )
        assert (
            build_status.reply_status(
                "essay_system",
                {"essay_id": seq},
                {"ok": True, "mid_phases": ["open_full"]},
            )
            is not None
        )

        # Fake process termination paths (None, already exited, timeout->kill, poll error, OSError)
        assert build_status._terminate_process(None) is False
        assert build_status._terminate_process(object()) is False

        class _DoneProc:
            def poll(self):
                return 0

            def terminate(self):
                pass

        assert build_status._terminate_process(_DoneProc()) is False

        class _TimeoutProc:
            killed = False

            def poll(self):
                return None

            def terminate(self):
                pass

            def wait(self, timeout=None):
                if not self.killed:
                    raise subprocess.TimeoutExpired("cmd", timeout or 0)
                return 0

            def kill(self):
                self.killed = True

        tp = _TimeoutProc()
        assert build_status._terminate_process(tp, grace_seconds=0.0) is True
        assert tp.killed is True

        class _NoArgWaitProc:
            def poll(self):
                return None

            def terminate(self):
                pass

            def wait(self):
                return 0

        assert build_status._terminate_process(_NoArgWaitProc()) is True

        class _ErrPollProc:
            def poll(self):
                raise RuntimeError("boom")

            def terminate(self):
                pass

        assert build_status._terminate_process(_ErrPollProc()) is False

        class _ErrTermProc:
            def poll(self):
                return None

            def terminate(self):
                raise OSError("dead")

        assert build_status._terminate_process(_ErrTermProc()) is False

        # saved_pack_status when pack is missing vs present
        assert build_status.saved_pack_status(seq) is not None
    finally:
        build_status.reset_status()


def test_confirm_binding_errors_and_vnext_health_damaged_states(workspace: Path) -> None:
    """confirm._card_refusal covers every tampered/missing card case; vnext_health reports damaged states."""
    del workspace
    from essay_writer.diagnostics import vnext_health
    from essay_writer.workspace import confirm, vnext_projects

    payload = {"essay_id": ESSAY, "x": 1}
    shown = {"title": "Card"}
    fp = confirm.card_digest(payload, shown)

    # Every refusal branch in _card_refusal
    assert confirm._card_refusal({"payload": payload}, fp, payload, card_shown=True) is not None  # type: ignore[arg-type]
    assert (
        confirm._card_refusal(
            {"payload": payload, "previewFingerprint": fp},  # type: ignore[arg-type]
            fp,
            payload,
            card_shown=False,
        )
        is not None
    )
    assert (
        confirm._card_refusal(
            {"payload": payload, "previewFingerprint": "wrong", "shown": shown},  # type: ignore[arg-type]
            "wrong",
            payload,
            card_shown=True,
        )
        is not None
    )
    assert (
        confirm._card_refusal(
            {"payload": payload, "previewFingerprint": fp, "shown": shown},  # type: ignore[arg-type]
            "",
            payload,
            card_shown=False,
        )
        is not None
    )
    assert (
        confirm._card_refusal(
            {"payload": payload, "previewFingerprint": fp, "shown": shown},  # type: ignore[arg-type]
            "0" * 64,
            payload,
            card_shown=True,
        )
        is not None
    )
    assert (
        confirm._card_refusal(
            {"payload": payload, "previewFingerprint": fp, "shown": shown},  # type: ignore[arg-type]
            fp,
            payload,
            card_shown=True,
        )
        is None
    )

    # vnext_health with damaged sequence state, damaged module state, archived module, and unreadable sequence.db
    from essay_writer.workspace.paths import write_last_saved

    seq = open_sequence()
    write_last_saved(ESSAY, 1)
    (work_dir(seq) / "sequence.db").write_bytes(b"corrupt-sqlite-bytes")
    db_state = vnext_health.sequence_db_state(seq)
    assert db_state == {"present": True, "readable": False}

    (work_dir(seq) / "state.json").write_text("{corrupt json", encoding="utf-8")
    mod2 = "HLT9002AA"
    (essay_dir(mod2)).mkdir(parents=True, exist_ok=True)
    (essay_dir(mod2) / "state.json").write_text("{corrupt json", encoding="utf-8")
    mod3 = "HLT9003AA"
    open_sequence(mod3)
    arch = vnext_projects.archive_module_direct(mod3)
    assert arch["ok"] is True
    unarch = vnext_projects.unarchive_module_direct(mod3)
    assert unarch["ok"] is True
    vnext_projects.archive_module_direct(mod3)
    packs = vnext_health.build_health_packs()
    states = {p.get("essay_id"): p.get("state") for p in packs}
    assert states.get(mod2) == "unreadable"
    assert mod3 not in states
    assert states.get(seq) == "unreadable"

    # Additional vnext_projects validation branches
    assert vnext_projects.archive_module_direct("invalid id!")["ok"] is False
    assert vnext_projects.unarchive_module_direct("NOPE9999AA")["ok"] is False
    assert vnext_projects.vnext_project_delete("NOPE9999AA", step="preview")["ok"] is False
    assert vnext_projects.modules_on_disk()
    assert vnext_projects.parse_sequence_id(seq) == (ESSAY, 1)
    assert vnext_projects.parse_sequence_id("not-a-seq") is None

    # vnext_projects archive/unarchive/delete/clone/upload preview & save on a real module
    mod4 = "HLT9004AA"
    seq4 = open_sequence(mod4)
    assert vnext_projects.vnext_project_delete(mod4, step="preview", version=seq4)["ok"] is True
    assert vnext_projects.vnext_project_delete(mod4, step="bad")["ok"] is False
    assert vnext_projects.vnext_project_delete(mod4, step="preview", where="bad")["ok"] is False
    assert vnext_projects.vnext_project_delete(mod4, step="preview")["ok"] is True
    assert vnext_projects.vnext_project_delete(mod4, step="save")["ok"] is True
    assert vnext_projects.stage_name({"word": {"final": True}})
    assert vnext_projects.stage_name({"revisions": [{}]})
    assert vnext_projects.stage_name({"validations": {"x": {"ok": True}}})
    assert vnext_projects.stage_name({"research": {"full": {"sources": []}}})
    assert vnext_projects.stage_name({"research": {"summary": {"sources": []}}})
    assert vnext_projects.stage_name({})

    mod5 = "HLT9005AA"
    seq5 = open_sequence(mod5)
    (work_dir(seq5) / "note.json").write_text(f'{{"id": "{seq5}"}}\n', encoding="utf-8")
    cloned = vnext_projects.vnext_sequence_clone(mod5, parent=seq5)
    assert cloned["ok"] is True
    assert vnext_projects.vnext_sequence_clone("invalid!", parent=seq5)["ok"] is False
    assert vnext_projects.vnext_upload_unassigned(mod5, "missing.pdf")["ok"] is False
    assert vnext_projects.vnext_upload_unassigned(mod5, "../escape.pdf")["ok"] is False


def test_server_cli_utility_flags(workspace: Path, capsys, monkeypatch: pytest.MonkeyPatch) -> None:
    """server.main handles --version, --debug-tail, --support-bundle, --check-update, and --clear-key cleanly."""
    del workspace
    from essay_writer import __version__, server

    server.main(["--version"])
    assert __version__ in capsys.readouterr().out

    server.main(["--debug-tail", "10"])
    capsys.readouterr()

    server.main(["--support-bundle"])
    capsys.readouterr()

    server.main(["--clear-key", "consensus"])
    capsys.readouterr()

    monkeypatch.setattr(
        "essay_writer.install.update.check_update",
        lambda **_kw: {
            "ok": True,
            "current": __version__,
            "latest": __version__,
            "up_to_date": True,
        },
    )
    server.main(["--check-update"])
    capsys.readouterr()


def test_state_damage_guards_and_vnext_upload_unassigned(workspace: Path) -> None:
    """state.py damage guards refuse corrupt journals/states; vnext_upload_unassigned moves loose files cleanly."""
    from essay_writer.workspace import state, vnext_projects

    assert state.commit_record_ok("bad") is False
    assert state.commit_record_ok({"pointer": {"current": "unknown"}}) is False
    assert state.commit_record_ok({"pointer": {"current": "1", "saved": "bad"}}) is False
    assert state.commit_record_ok({"pointer": {"current": "1", "saved": []}}) is True
    assert (
        state.commit_record_ok(
            {"pointer": {"current": "1", "saved": []}, "note": "tracking/1.md", "note_text": "ok"}
        )
        is True
    )

    seq = open_sequence()
    seq_root = work_dir(seq)
    assert state.journal_damaged(seq_root) is False
    assert state.record_damage_refusal(seq) is None

    journal = seq_root / state.STAGE_COMMIT
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text("{bad json", encoding="utf-8")
    assert state.journal_damaged(seq_root) is True
    with pytest.raises(state.DamagedStageCommit):
        state.raise_if_journal_damaged(seq_root)
    ref_stage = state.record_damage_refusal(seq)
    assert ref_stage is not None and ref_stage["refused"] == "stage"

    (seq_root / "state.json").write_text("{corrupt", encoding="utf-8")
    ref_both = state.record_damage_refusal(seq)
    assert ref_both is not None and ref_both["refused"] == "state"

    assert state.refusal_for_damage(state.DamagedState()) is not None
    assert state.refusal_for_damage(state.DamagedStageCommit()) is not None
    assert state.refusal_for_damage(ValueError("other")) is None

    @state.guard_damaged_records
    def _raise_commit() -> None:
        raise state.DamagedStageCommit()

    assert _raise_commit()["refused"] == "stage"

    @state.guard_damaged_records
    def _raise_other() -> None:
        raise ValueError("propagate")

    with pytest.raises(ValueError, match="propagate"):
        _raise_other()

    # vnext_upload_unassigned happy path + localPaths validation
    from essay_writer.workspace.paths import unassigned_dir

    loose_dir = unassigned_dir()
    loose_dir.mkdir(parents=True, exist_ok=True)
    (loose_dir / "reading.md").write_text("Smith (2020) Reading notes.\n", encoding="utf-8")
    mod = "UPL9006AA"
    open_sequence(mod)
    moved = vnext_projects.vnext_upload_unassigned("reading.md", step="save", module=mod)
    assert moved["ok"] is True, moved
    assert (uploads_dir(mod) / "reading.md").is_file()
    assert vnext_projects._normalize_local_paths("a.pdf") == ["a.pdf"]
    assert vnext_projects._normalize_local_paths(["a.pdf", " ", "b.pdf"]) == ["a.pdf", "b.pdf"]
    assert vnext_projects._validate_local_file("")[1] is not None
    assert vnext_projects._validate_local_file("relative/path.pdf")[1] is not None
