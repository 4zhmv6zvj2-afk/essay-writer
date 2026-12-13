"""Regressions for Word final, recovery, withheld cites, and diary columns."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from helpers import (
    ESSAY,
    add_page_number_footer,
    open_sequence,
    plant_review_word_hash,
    plant_reviewed_word,
)
from lxml import etree

from essay_writer import student_voice
from essay_writer.brief.assignment_gate import top_column_quote
from essay_writer.citations import not_in_sources
from essay_writer.citations.harvard import HarvardCatalog
from essay_writer.stages import late_chain
from essay_writer.stages.late_chain import _reference_lines_from_docx, write_stage10
from essay_writer.word import docx_primitives, draft_record, word
from essay_writer.word.docx_primitives import MAX_DOCX_MEMBER_BYTES, open_docx_safe
from essay_writer.word.word import word_manifest, write_docx
from essay_writer.workspace import intake
from essay_writer.workspace.paths import essay_dir, module_code, work_dir
from essay_writer.workspace.state import load_state, save_state

MODULE = "MOD1004AA"
JONES_LINE = "Jones, A. (2021) 'Port calls', Harbour Journal, 2(1), pp. 1-3."
SMITH_LINE = "Smith, J. (2020) 'Chokepoints and crude', Maritime Policy, 12(3), pp. 4-9."
ALDEN_LINE = "Alden, P. (2019) Port calls remain seasonal."
BERRY_LINE = "Berry, K. (2018) Tides mark the channel."


def _brief(text: str) -> None:
    folder = essay_dir(MODULE)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(text, encoding="utf-8")


def _save(seq: str, pack: dict) -> None:
    state = load_state(seq)
    state["saved_pack"] = pack
    save_state(seq, state)


def _paragraphs(path) -> list[str]:
    document = Document(str(path))
    return [paragraph.text.strip() for paragraph in document.paragraphs if paragraph.text.strip()]


def _references(path) -> list[str]:
    texts = _paragraphs(path)
    if "References" not in texts:
        return []
    return texts[texts.index("References") + 1 :]


def test_word_count_outside_the_brief_band_is_not_written(workspace):
    """A count outside the brief band blocks Word and does not set the flag."""
    _brief(
        "Genre: report\n"
        "Assignment title: Individual report\n"
        "Question: How do chokepoints constrain the corridor?\n"
        "Word count: 2000 words, plus or minus 10%.\n"
    )
    seq = open_sequence(MODULE)
    pack = {
        "essay_id": seq,
        "title": "Individual report",
        "assessment": "Individual report",
        "referencing": "harvard",
        "conclusion": "noted",
        "references_markdown": ALDEN_LINE,
        "sections": [
            {
                "heading": "Notes",
                "body": "The corridor depends on a narrow strait.",
            }
        ],
    }
    _save(seq, pack)
    source = work_dir(seq) / "output" / f"{seq}.docx"
    final = work_dir(seq) / "output" / f"{MODULE}-10" / f"{MODULE}-final.docx"
    refused = write_stage10(seq)
    assert refused["ok"] is False
    assert refused["refused"] == "word-count"
    assert refused["sequence_written"] is False
    assert refused["copied"] is False
    assert not source.is_file()
    assert not final.exists()
    state = load_state(seq)
    assert state.get("word_count_acknowledged") is not True
    saved = state.get("saved_pack")
    assert isinstance(saved, dict)
    assert saved.get("word_count_acknowledged") is not True

    saved["word_count_acknowledged"] = True
    _save(seq, saved)
    plant_reviewed_word(seq, saved)
    allowed = write_stage10(seq)
    assert allowed["sequence_written"] is True, allowed
    assert source.is_file()
    assert final.is_file()
    assert final.read_bytes() == source.read_bytes()
    assert load_state(seq).get("word_count_acknowledged") is not True


def test_withheld_cite_leaves_the_body_and_the_reference_list(workspace):
    """A cite the gate already withheld leaves the reference list while section prose stays untouched."""
    _brief(
        "Genre: report\n"
        "Assignment title: Individual report\n"
        "Question: How do chokepoints constrain the corridor?\n"
    )
    seq = open_sequence(MODULE)
    upload = workspace / "uploads" / MODULE
    upload.mkdir(parents=True, exist_ok=True)
    (upload / "smith.md").write_text(
        "Smith, J. (2020) Chokepoints and crude.\nThe Strait handles a large share of flows.\n",
        encoding="utf-8",
    )
    (upload / "jones.md").write_text(
        "Jones, A. (2021) Port calls.\nPort calls remain seasonal.\n",
        encoding="utf-8",
    )
    record = work_dir(seq) / "cite-fit.json"
    record.write_text(
        json.dumps({"ok": [], "rejected": [], "withheld": ["smith, 2020"]}) + "\n",
        encoding="utf-8",
    )
    pack = {
        "essay_id": seq,
        "title": "Individual report",
        "assessment": "Individual report",
        "referencing": "harvard",
        "conclusion": "noted",
        "references_markdown": f"{SMITH_LINE}\n{JONES_LINE}",
        "sections": [
            {
                "heading": "Notes",
                "body": "The strait matters (Smith, 2020). The port matters (Jones, 2021).",
            }
        ],
        "sources": [
            {
                "id": "src-smith",
                "short_id": "S1",
                "origin": "upload",
                "locator": f"uploads/{MODULE}/smith.md",
                "author": "Smith, J.",
                "year": "2020",
                "title": "Chokepoints and crude",
                "quote": "The Strait handles a large share of flows.",
            },
            {
                "id": "src-jones",
                "short_id": "S2",
                "origin": "upload",
                "locator": f"uploads/{MODULE}/jones.md",
                "author": "Jones, A.",
                "year": "2021",
                "title": "Port calls",
                "quote": "Port calls remain seasonal.",
            },
        ],
    }
    _prose_prepared, prose_report = word_manifest(seq, pack)
    assert any("Smith" in line for line in prose_report["references"])

    record.write_text(
        json.dumps({"ok": [], "rejected": [], "withheld": ["s1"]}) + "\n",
        encoding="utf-8",
    )
    _prepared, report = word_manifest(seq, pack)
    assert "(Smith, 2020)" in " ".join(section["body"] for section in report["sections"])
    assert all("Smith" not in line for line in report["references"])
    path = work_dir(seq) / "output" / f"{seq}.docx"
    write_docx(seq, _prepared, report, path)
    body = "\n".join(_paragraphs(path))
    assert "Smith, J. (2020)" not in body
    assert "(Jones, 2021)" in body
    refs = _references(path)
    assert any("Jones" in line for line in refs)
    assert all("Smith" not in line for line in refs)


def test_recovery_keeps_file_lines_and_does_not_invent(workspace):
    """A missing pack rebuilds from the docx and does not add research-only lines."""
    _brief(
        "Genre: report\n"
        "Assignment title: Individual report\n"
        "Question: How do chokepoints constrain the corridor?\n"
    )
    seq = open_sequence(MODULE)
    state = load_state(seq)
    state["saved_pack"] = None
    state["research"] = {
        "summary": {
            "sources": [
                {
                    "id": "src-smith",
                    "origin": "upload",
                    "locator": f"uploads/{MODULE}/smith.md",
                    "author": "Smith, J.",
                    "year": "2020",
                    "title": "Chokepoints and crude",
                    "quote": "The Strait handles a large share of flows.",
                }
            ]
        },
        "full": None,
    }
    save_state(seq, state)
    source = work_dir(seq) / "output" / f"{seq}.docx"
    source.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    document.add_heading("Notes", level=1)
    document.add_paragraph("The corridor depends on a narrow strait.")
    document.add_heading("References", level=1)
    document.add_paragraph(BERRY_LINE)
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = ALDEN_LINE
    add_page_number_footer(document)
    document.save(str(source))
    before = source.read_bytes()
    plant_review_word_hash(seq, source)

    final = write_stage10(seq)
    assert final["sequence_written"] is True, final
    final_docx = (
        work_dir(seq) / "output" / f"{module_code(seq)}-10" / f"{module_code(seq)}-final.docx"
    )
    from essay_writer.stages.late_chain import _reference_lines_from_docx

    refs = _reference_lines_from_docx(Document(str(final_docx)))
    joined = "\n".join(refs)
    assert BERRY_LINE in joined
    assert ALDEN_LINE in joined
    assert "Smith" not in joined
    assert source.read_bytes() == before
    assert final_docx.read_bytes() == before


def test_blank_registration_does_not_record_the_final(workspace):
    """An empty required registration number is refused and is not the final."""
    _brief(
        "Genre: report\n"
        "Assignment title: Individual report\n"
        "Question: How do chokepoints constrain the corridor?\n"
        "Title page: registration number.\n"
    )
    seq = open_sequence(MODULE)
    pack = {
        "essay_id": seq,
        "title": "Individual report",
        "assessment": "Individual report",
        "referencing": "harvard",
        "conclusion": "noted",
        "registration_number": "   ",
        "references_markdown": ALDEN_LINE,
        "sections": [{"heading": "Notes", "body": "The corridor depends on a narrow strait."}],
    }
    _save(seq, pack)
    source = work_dir(seq) / "output" / f"{seq}.docx"
    final = work_dir(seq) / "output" / f"{module_code(seq)}-10" / f"{module_code(seq)}-final.docx"
    refused = write_stage10(seq)
    assert refused["ok"] is False, refused
    assert refused["refused"] == "title-page"
    assert refused["sequence_written"] is False
    assert refused["copied"] is False
    assert not source.is_file()
    assert not final.exists()


def test_unmounted_documents_is_not_created(workspace):
    """A missing Documents mount does not invent the folder or report a copy."""
    _brief(
        "Genre: report\n"
        "Assignment title: Individual report\n"
        "Question: How do chokepoints constrain the corridor?\n"
    )
    seq = open_sequence(MODULE)
    pack = {
        "essay_id": seq,
        "title": "Individual report",
        "assessment": "Individual report",
        "referencing": "harvard",
        "conclusion": "noted",
        "word_count_acknowledged": True,
        "references_markdown": ALDEN_LINE,
        "sections": [{"heading": "Notes", "body": "The corridor depends on a narrow strait."}],
    }
    _save(seq, pack)
    plant_reviewed_word(seq, pack)
    missing = workspace / "Documents"
    result = write_stage10(seq, documents=missing)
    assert result["copied"] is False
    assert result.get("reason") == "mac-not-mounted"
    assert not missing.exists()
    assert not (workspace / "Documents").exists()


def test_confirm_retry_keeps_the_unmounted_reason(workspace):
    """A later confirm of an unmounted build still says the Mac folder is absent."""
    _brief(
        "Genre: report\n"
        "Assignment title: Individual report\n"
        "Question: How do chokepoints constrain the corridor?\n"
    )
    seq = open_sequence(MODULE)
    pack = {
        "essay_id": seq,
        "title": "Individual report",
        "assessment": "Individual report",
        "referencing": "harvard",
        "conclusion": "noted",
        "word_count_acknowledged": True,
        "references_markdown": ALDEN_LINE,
        "sections": [{"heading": "Notes", "body": "The corridor depends on a narrow strait."}],
    }
    _save(seq, pack)
    plant_reviewed_word(seq, pack)
    missing = workspace / "Documents"
    built = write_stage10(seq, documents=missing)
    assert built.get("reason") == "mac-not-mounted"
    assert built.get("sequence_written") is True
    again = write_stage10(seq, documents=missing)
    assert again.get("reused") is True
    assert again.get("reason") == "mac-not-mounted"
    from essay_writer.stages.late_chain import finish_stage_reply
    from essay_writer.stages.next_step import STAGE10_UNMOUNTED

    finished = finish_stage_reply(
        {"ok": True, "stored": True, "final_word": dict(again)},
        seq,
        "10",
    )
    spoken = str(finished.get("next") or "")
    assert spoken.startswith(STAGE10_UNMOUNTED)
    assert not spoken.startswith("Open ")


def test_diary_column_keeps_the_printed_name(workspace):
    """The quote uses the column header printed on the diary table."""
    del workspace
    table = (
        "| Clarity of the decisions | 70 + |\n| --- | --- |\n| Reflection | exact and evidenced |\n"
    )
    quoted = top_column_quote(table, "70+")
    assert quoted.startswith("70 +")
    assert "exact and evidenced" in quoted
    assert "mark scheme" not in quoted.casefold()


def test_rewritten_sequence_file_refreshes_the_final(workspace):
    """The sequence -10 final is the bytes just written, not a stale parent copy."""
    _brief(
        "Genre: report\n"
        "Assignment title: Individual report\n"
        "Question: How do chokepoints constrain the corridor?\n"
    )
    seq = open_sequence(MODULE)
    pack = {
        "essay_id": seq,
        "title": "Individual report",
        "assessment": "Individual report",
        "referencing": "harvard",
        "conclusion": "noted",
        "references_markdown": ALDEN_LINE,
        "sections": [{"heading": "Notes", "body": "The corridor depends on a narrow strait."}],
    }
    _save(seq, pack)
    source = plant_reviewed_word(seq, pack)
    final = work_dir(seq) / "output" / f"{MODULE}-10" / f"{MODULE}-final.docx"
    final.parent.mkdir(parents=True, exist_ok=True)
    stale = Document()
    stale.add_paragraph("stale parent final")
    stale.save(str(final))
    stale_bytes = final.read_bytes()
    result = write_stage10(seq)
    assert result["sequence_written"] is True, result
    assert source.is_file()
    assert final.read_bytes() == source.read_bytes()
    assert final.read_bytes() != stale_bytes


def test_empty_footer_does_not_record_the_sequence_final(workspace, monkeypatch):
    """An empty footer refuses the write and does not copy the sequence file to the final."""
    _brief(
        "Genre: report\n"
        "Assignment title: Individual report\n"
        "Question: How do chokepoints constrain the corridor?\n"
    )
    seq = open_sequence(MODULE)
    pack = {
        "essay_id": seq,
        "title": "Individual report",
        "assessment": "Individual report",
        "referencing": "harvard",
        "conclusion": "noted",
        "references_markdown": ALDEN_LINE,
        "sections": [{"heading": "Notes", "body": "The corridor depends on a narrow strait."}],
    }
    _save(seq, pack)
    source = plant_reviewed_word(seq, pack)
    final = work_dir(seq) / "output" / f"{MODULE}-10" / f"{MODULE}-final.docx"
    source.parent.mkdir(parents=True, exist_ok=True)
    planted = Document()
    planted.add_paragraph("sequence file with no page number")
    planted.save(str(source))
    before = source.read_bytes()
    final.parent.mkdir(parents=True, exist_ok=True)
    stale = Document()
    stale.add_paragraph("stale parent final")
    stale.save(str(final))
    stale_bytes = final.read_bytes()

    def _empty(*_args, **_kwargs):
        from essay_writer.word.docx_primitives import EmptyFooter

        raise EmptyFooter()

    monkeypatch.setattr("essay_writer.word.word.write_docx", _empty)
    refused = write_stage10(seq)
    assert refused["ok"] is False
    assert refused["refused"] == "footer"
    assert refused["sequence_written"] is False
    assert refused["copied"] is False
    assert source.read_bytes() == before
    assert final.read_bytes() == stale_bytes


def test_docx_gridspan_and_vmerge_do_not_oom_or_recurse(tmp_path: Path) -> None:
    doc = Document()
    doc.add_heading("References", level=1)
    vmerge_rows = "".join(
        "<w:tr><w:tc><w:tcPr><w:vMerge/></w:tcPr><w:p><w:r><w:t>Row</w:t></w:r></w:p></w:tc></w:tr>"
        for _ in range(1200)
    )
    tbl_xml = (
        '<w:tbl xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:tr><w:tc><w:tcPr><w:gridSpan w:val="1000000000"/></w:tcPr>'
        "<w:p><w:r><w:t>Smith (2020) Huge Span.</w:t></w:r></w:p></w:tc></w:tr>"
        '<w:tr><w:tc><w:tcPr><w:vMerge w:val="restart"/></w:tcPr>'
        "<w:p><w:r><w:t>Jones (2021) VMerge Head.</w:t></w:r></w:p></w:tc></w:tr>"
        f"{vmerge_rows}"
        "</w:tbl>"
    )
    doc.element.body.append(etree.fromstring(tbl_xml))
    docx_path = tmp_path / "evil-table.docx"
    doc.save(str(docx_path))

    text = not_in_sources.read_gathered_text(docx_path)
    assert "Smith (2020) Huge Span." in text
    assert "Jones (2021) VMerge Head." in text

    opened = open_docx_safe(docx_path)
    ref_lines = _reference_lines_from_docx(opened)
    assert any("Smith (2020)" in line for line in ref_lines)


def test_docx_zip_bomb_and_bad_footer_are_refused(tmp_path: Path) -> None:
    # Oversized XML member compressed small
    huge_payload = (
        b"<w:p><w:r><w:t>" + (b"A" * (MAX_DOCX_MEMBER_BYTES + 1024)) + b"</w:t></w:r></w:p>"
    )
    doc_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b"<w:body>" + huge_payload + b"</w:body></w:document>"
    )
    bomb_path = tmp_path / "bomb.docx"
    bomb_doc = Document()
    bomb_doc.add_paragraph("seed")
    bomb_doc.save(str(bomb_path))
    bomb_buf = io.BytesIO()
    with (
        zipfile.ZipFile(bomb_path, "r") as zin,
        zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        for item in zin.infolist():
            if item.filename != "word/document.xml":
                zout.writestr(item, zin.read(item.filename))
        zout.writestr("word/document.xml", doc_xml)
    bomb_path.write_bytes(bomb_buf.getvalue())
    with pytest.raises(ValueError):
        open_docx_safe(bomb_path)

    bad_footer_docx = tmp_path / "bad-footer.docx"
    doc = Document()
    doc.add_paragraph("Body")
    doc.save(str(bad_footer_docx))
    # Replace word/footer1.xml with invalid UTF-8
    buf = io.BytesIO()
    with (
        zipfile.ZipFile(bad_footer_docx, "r") as zin,
        zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        for item in zin.infolist():
            if item.filename != "word/footer1.xml":
                zout.writestr(item, zin.read(item.filename))
        zout.writestr("word/footer1.xml", b"\xff\xfe\xfd")
    bad_footer_docx.write_bytes(buf.getvalue())
    refusal = word.empty_footer_refusal(bad_footer_docx)
    assert isinstance(refusal, dict) and refusal.get("ok") is False


def _craft_xpath_injection_docx(path: Path) -> None:
    doc = Document()
    para = doc.add_paragraph("Introduction")
    p_pr = para._p.get_or_add_pPr()
    p_style = OxmlElement("w:pStyle")
    p_style.set(qn("w:val"), 'Heading1" or "a"="a')
    p_pr.append(p_style)
    doc.add_paragraph("Body paragraph line")
    doc.save(path)


def test_docx_readers_handle_xpath_hostile_style_ids(workspace: Path, tmp_path: Path) -> None:
    seq = open_sequence()
    bad_docx = tmp_path / "hostile-style.docx"
    _craft_xpath_injection_docx(bad_docx)

    doc = docx_primitives.open_docx_safe(bad_docx)
    styles = docx_primitives.docx_style_names(doc)
    assert docx_primitives.paragraph_style_name(doc.paragraphs[0], styles).startswith("Heading")

    # Every migrated reader should succeed without XPathEvalError.
    report = HarvardCatalog.from_sources(()).verify(bad_docx)
    assert report.ok is True, report.misses
    headings, paras = intake._docx_parts(bad_docx)
    assert paras
    text, style = late_chain._paragraph_text_style(doc.paragraphs[0], styles)
    assert text == "Introduction" and style.startswith("Heading")
    assert word.read_citation_fields(doc, []).paragraphs[0] == "Introduction"

    out = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output" / f"{seq}.docx"
    out.parent.mkdir(parents=True, exist_ok=True)
    _craft_xpath_injection_docx(out)
    verdict = draft_record.evaluate_word_band(
        {"min": 1, "max": 2}, counted=5, essay_id=seq, sections=[]
    )
    assert verdict.baseline is True


def test_open_docx_safe_reads_path_once_and_enforces_bounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docx_path = tmp_path / "sample.docx"
    seed = Document()
    seed.add_paragraph("Single read body")
    seed.save(docx_path)

    real_validate = docx_primitives.validate_docx_archive
    real_document = docx_primitives.Document
    validate_sources: list[Any] = []
    document_sources: list[Any] = []

    def _spy_validate(source: Any) -> None:
        validate_sources.append(source)
        real_validate(source)

    def _spy_document(source: Any = None) -> Any:
        document_sources.append(source)
        return real_document(source)

    real_path_open = Path.open
    open_count = {"n": 0}

    def _counting_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == docx_path:
            open_count["n"] += 1
        return real_path_open(self, *args, **kwargs)

    monkeypatch.setattr(docx_primitives, "validate_docx_archive", _spy_validate)
    monkeypatch.setattr(docx_primitives, "Document", _spy_document)
    monkeypatch.setattr(Path, "open", _counting_open)

    opened = docx_primitives.open_docx_safe(docx_path)
    assert opened.paragraphs[0].text == "Single read body"
    assert open_count["n"] == 1
    assert len(validate_sources) == 1 and isinstance(validate_sources[0], bytes)
    assert len(document_sources) == 1 and isinstance(document_sources[0], io.BytesIO)

    opened_str = docx_primitives.open_docx_safe(str(docx_path))
    assert opened_str.paragraphs[0].text == "Single read body"
    assert open_count["n"] == 2
    assert len(validate_sources) == 2 and isinstance(validate_sources[1], bytes)
    assert len(document_sources) == 2 and isinstance(document_sources[1], io.BytesIO)

    # Symlink rejection (both open_docx_safe and validate_docx_archive)
    sym_path = tmp_path / "link.docx"
    sym_path.symlink_to(docx_path)
    with pytest.raises(ValueError, match="symlink"):
        docx_primitives.open_docx_safe(sym_path)
    assert len(validate_sources) == 2 and len(document_sources) == 2
    with pytest.raises(ValueError, match="symlink"):
        docx_primitives.validate_docx_archive(sym_path)

    # Oversized file rejected before buffering
    monkeypatch.undo()
    monkeypatch.setattr(docx_primitives, "MAX_DOCX_FILE_BYTES", 16)
    oversized_opened = {"flag": False}

    def _forbid_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == docx_path:
            oversized_opened["flag"] = True
            raise AssertionError("oversized file should not be opened")
        return real_path_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _forbid_open)
    with pytest.raises(ValueError, match="size limit"):
        docx_primitives.open_docx_safe(docx_path)
    assert oversized_opened["flag"] is False
    with pytest.raises(ValueError, match="size limit"):
        docx_primitives.validate_docx_archive(docx_path)

    # Growing file cannot bypass the cap while streaming
    monkeypatch.undo()
    tiny_path = tmp_path / "growing.docx"
    tiny_path.write_bytes(b"PK")
    monkeypatch.setattr(docx_primitives, "MAX_DOCX_FILE_BYTES", 8)
    bytes_read = {"n": 0}

    class _GrowingHandle:
        def __enter__(self) -> _GrowingHandle:
            return self

        def __exit__(self, *_a: Any) -> None:
            pass

        def read(self, size: int = -1) -> bytes:
            chunk = b"x" * (64 if size < 0 else size)
            bytes_read["n"] += len(chunk)
            return chunk

    def _growing_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == tiny_path:
            return _GrowingHandle()
        return real_path_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _growing_open)
    with pytest.raises(ValueError, match="size limit"):
        docx_primitives.open_docx_safe(tiny_path)
    assert bytes_read["n"] == 9

    # Missing file propagates OSError unchanged; corrupt archive wraps parse failure in ValueError
    monkeypatch.undo()
    with pytest.raises(FileNotFoundError):
        docx_primitives.open_docx_safe(tmp_path / "missing.docx")
    bad_zip = tmp_path / "corrupt.docx"
    bad_zip.write_bytes(b"not a zip")
    with pytest.raises(ValueError, match="could not be opened"):
        docx_primitives.open_docx_safe(bad_zip)


def test_student_voice_sentinel_oob_and_word_field_backslash_escape() -> None:
    text = "Draft text with literal \x00999\x00 marker"
    assert "\x00999\x00" in student_voice.say(text)

    sources = [
        {
            "id": "S1",
            "short_id": "S1",
            "source_id": "Smith\\",
            "author": "Smith",
            "year": 2024,
            "title": "T",
        }
    ]
    data = word.render_word(
        {"title": "T", "sections": [{"heading": "H", "paragraphs": ["See [@S1, p. 12]."]}]},
        sources,
        {"module": "MOD1004AA"},
    )
    doc = Document(io.BytesIO(data))
    xml = "".join(p._p.xml for p in doc.paragraphs)
    assert 'CITATION "Smith\\\\" \\p "12"' in xml
