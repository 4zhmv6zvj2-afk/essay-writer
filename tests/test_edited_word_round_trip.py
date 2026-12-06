"""Round-trip tests for stage 10 recovery of edited Word files."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from docx import Document
from docx.oxml.ns import qn
from helpers import ESSAY, open_sequence

from essay_writer.late_chain import (
    _load_stage10_pack,
    _pack_from_docx,
    _reference_lines_from_docx,
    _source_for_reference_line,
)
from essay_writer.paths import essay_dir, work_dir
from essay_writer.records import write_json
from essay_writer.state import load_state, save_state
from essay_writer.word import render_word


def _write_brief(module: str = ESSAY) -> None:
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        f"Module code: {module}\n"
        "Module title: Corridor Practice\n"
        "Assignment title: Supply chain report\n"
        "Question: How do chokepoints constrain the corridor?\n"
        "Length: 10-500 words.\n",
        encoding="utf-8",
    )


def _save_sources(seq: str, entries: list[dict[str, Any]]) -> None:
    write_json(
        work_dir(seq) / "sources.json",
        {"written": True, "entries": entries, "short_ids_issued": len(entries)},
        mkdir=True,
    )


def _clear_saved_pack(seq: str) -> None:
    state = load_state(seq)
    state["saved_pack"] = None
    save_state(seq, state)


def _stage_docx_path(seq: str) -> Path:
    path = work_dir(seq) / "output" / f"{seq}.docx"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _strip_citation_fields(paragraph: Any, *, keep_visible: bool) -> None:
    """Remove Word field elements from ``paragraph``, optionally keeping visible result text."""
    depth = 0
    in_result = False
    to_remove: list[Any] = []
    for child in list(paragraph._p):
        if child.tag == qn("w:fldSimple"):
            if not keep_visible:
                to_remove.append(child)
            else:
                for run in child.findall(qn("w:r")):
                    child.addprevious(run)
                to_remove.append(child)
            continue
        if child.tag != qn("w:r"):
            continue
        fld_char = child.find(qn("w:fldChar"))
        if fld_char is not None:
            kind = fld_char.get(qn("w:fldCharType"))
            if kind == "begin":
                depth += 1
                in_result = False
                to_remove.append(child)
            elif kind == "separate" and depth == 1:
                in_result = True
                to_remove.append(child)
            elif kind == "end" and depth > 0:
                depth -= 1
                if depth == 0:
                    in_result = False
                to_remove.append(child)
            else:
                to_remove.append(child)
            continue
        if child.find(qn("w:instrText")) is not None:
            to_remove.append(child)
            continue
        if depth > 0 and in_result and not keep_visible:
            to_remove.append(child)
    for node in to_remove:
        paragraph._p.remove(node)


def _render_two_section_doc(seq: str) -> Path:
    render_sources = [
        {"source_id": "S3", "author": "Smith, A.", "year": "2020", "title": "First study"},
        {"source_id": "S4", "author": "Jones, B.", "year": "2021", "title": "Second study"},
    ]
    draft = {
        "title": "Supply chain report",
        "sections": [
            {
                "heading": "## Kept",
                "paragraphs": ["Keep this claim [@S3, p. 12]."],
            },
            {
                "heading": "## Moved",
                "paragraphs": ["Move this claim [@S4]."],
            },
        ],
    }
    docx_bytes = render_word(
        draft,
        render_sources,
        {"module": ESSAY, "assignment_title": "Supply chain report"},
    )
    source_path = _stage_docx_path(seq)
    source_path.write_bytes(docx_bytes)

    # S3 carries different metadata while S9 carries the visible Smith, A. (2020) name.
    _save_sources(
        seq,
        [
            {"source_id": "S3", "author": "Other, Z.", "year": "1999", "title": "Unrelated"},
            {"source_id": "S4", "author": "Jones, B.", "year": "2021", "title": "Second study"},
            {"source_id": "S9", "author": "Smith, A.", "year": "2020", "title": "First study"},
        ],
    )
    return source_path


def _section_by_heading(pack: dict[str, Any], heading: str) -> dict[str, Any]:
    for section in pack["sections"]:
        if section["heading"] == heading:
            return section
    raise AssertionError(f"Missing section {heading!r}: {pack['sections']}")


def test_edited_word_moves_paragraph_deletes_field_and_adds_sentence(workspace: Path) -> None:
    """Moving a paragraph, deleting a field, and adding prose recovers under the new heading."""
    _write_brief()
    seq = open_sequence(ESSAY)
    _clear_saved_pack(seq)
    source_path = _render_two_section_doc(seq)

    doc = Document(str(source_path))
    kept_para = next(p for p in doc.paragraphs if "Keep this claim" in p.text)
    moved_para = next(p for p in doc.paragraphs if "Move this claim" in p.text)

    _strip_citation_fields(moved_para, keep_visible=False)
    for run in reversed(list(moved_para.runs)):
        if run.text:
            run.text = run.text.rstrip()
            if not run.text.endswith("."):
                run.text += "."
            break
    kept_para._p.addnext(moved_para._p)

    added_para = doc.add_paragraph("Added sentence.")
    moved_para._p.addnext(added_para._p)
    doc.save(str(source_path))

    body: dict[str, Any] = {}
    pack, pack_path, saved_pack_state, _ref_count = _load_stage10_pack(seq, source_path, body)

    assert pack is not None
    assert saved_pack_state == "null"
    assert pack_path == "read_citation_fields"
    assert body["pack_path"] == "read_citation_fields"

    kept_body = _section_by_heading(pack, "Kept")["body"]
    moved_body = _section_by_heading(pack, "Moved")["body"]

    assert "[@S3, p. 12]" in kept_body
    assert "Move this claim" in kept_body
    assert "Move this claim" not in moved_body
    assert "Added sentence." in kept_body
    assert "[@S4]" not in kept_body
    assert "[@S4]" not in moved_body
    assert "@S9" not in kept_body
    assert pack["plain_citations"] == []


def test_edited_word_unlinked_citation_text_is_listed_not_marked(workspace: Path) -> None:
    """Citation-like text left behind with no field is listed in plain_citations, not marked."""
    _write_brief()
    seq = open_sequence(ESSAY)
    _clear_saved_pack(seq)
    source_path = _render_two_section_doc(seq)

    doc = Document(str(source_path))
    kept_para = next(p for p in doc.paragraphs if "Keep this claim" in p.text)
    moved_para = next(p for p in doc.paragraphs if "Move this claim" in p.text)

    _strip_citation_fields(moved_para, keep_visible=True)
    kept_para._p.addnext(moved_para._p)
    added_para = doc.add_paragraph("Added sentence.")
    moved_para._p.addnext(added_para._p)
    doc.save(str(source_path))

    body: dict[str, Any] = {}
    pack, pack_path, _saved_state, _ref_count = _load_stage10_pack(seq, source_path, body)

    assert pack is not None
    assert pack_path == "read_citation_fields"

    kept_body = _section_by_heading(pack, "Kept")["body"]
    moved_body = _section_by_heading(pack, "Moved")["body"]

    assert "[@S3, p. 12]" in kept_body
    assert "Move this claim" in kept_body
    assert "Move this claim" not in moved_body
    assert "Added sentence." in kept_body
    assert "[@S4]" not in kept_body
    assert "[@S4]" not in moved_body
    assert "@S9" not in kept_body
    assert "(Jones, 2021)" in pack["plain_citations"]
    assert "(Jones, 2021)" in body["plain_citations"]


def test_edited_word_with_all_fields_removed_recovers_via_pack_from_docx(
    workspace: Path,
) -> None:
    """When all citation fields are removed, recovery uses _pack_from_docx and keeps old helpers."""
    assert callable(_pack_from_docx)
    assert callable(_reference_lines_from_docx)
    assert callable(_source_for_reference_line)

    _write_brief()
    seq = open_sequence(ESSAY)
    _clear_saved_pack(seq)
    source_path = _render_two_section_doc(seq)

    doc = Document(str(source_path))
    for para in doc.paragraphs:
        _strip_citation_fields(para, keep_visible=True)
    doc.save(str(source_path))

    body: dict[str, Any] = {}
    pack, pack_path, _saved_state, _ref_count = _load_stage10_pack(seq, source_path, body)

    assert pack is not None
    assert pack_path == "read_paragraphs"
    assert body["pack_path"] == "read_paragraphs"
    assert "[@S3" not in _section_by_heading(pack, "Kept")["body"]
    assert "[@S4]" not in _section_by_heading(pack, "Moved")["body"]
