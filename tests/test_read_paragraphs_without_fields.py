"""Tests for stage 10 paragraph recovery when a Word file has no citation fields."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from docx import Document
from helpers import ESSAY, open_sequence, plant_review_word_hash

from essay_writer.stages import late_chain
from essay_writer.stages.late_chain import (
    _load_stage10_pack,
    _pack_from_saved_draft,
    _reference_lines_from_docx,
    write_stage10,
)
from essay_writer.word.word import render_word, write_docx
from essay_writer.workspace.durable import write_json
from essay_writer.workspace.paths import essay_dir, work_dir
from essay_writer.workspace.state import load_state, save_state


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


def _clear_saved_pack(seq: str) -> None:
    state = load_state(seq)
    state["saved_pack"] = None
    save_state(seq, state)


def _stage_docx_path(seq: str) -> Path:
    path = work_dir(seq) / "output" / f"{seq}.docx"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def test_load_stage10_pack_reads_no_field_docx_as_paragraphs_without_pack_from_docx(
    workspace: Path,
) -> None:
    """A Word file with no citation fields recovers via read_paragraphs without _pack_from_docx."""
    _write_brief()
    seq = open_sequence(ESSAY)
    _clear_saved_pack(seq)

    ref_line = "Smith, A. (2020) Corridor evidence."
    write_json(
        work_dir(seq) / "sources.json",
        {
            "written": True,
            "entries": [
                {
                    "source_id": "S3",
                    "author": "Smith, A.",
                    "year": "2020",
                    "title": "Corridor evidence",
                    "reference": ref_line,
                }
            ],
            "short_ids_issued": 1,
        },
        mkdir=True,
    )

    doc = Document()
    doc.add_paragraph("Supply chain report")
    doc.add_heading("Analysis", level=1)
    doc.add_paragraph("Visible prose cites Smith (2020) and (Smith, 2020).")
    doc.add_heading("References", level=1)
    doc.add_paragraph(ref_line)
    source_path = _stage_docx_path(seq)
    doc.save(str(source_path))

    body: dict[str, Any] = {}
    pack, pack_path, saved_pack_state, _ref_count = _load_stage10_pack(seq, source_path, body)

    assert pack is not None
    assert saved_pack_state == "null"
    assert pack_path == "read_paragraphs"
    assert body["pack_path"] == "read_paragraphs"
    assert pack["sections"] == [
        {
            "heading": "Analysis",
            "body": "Visible prose cites Smith (2020) and (Smith, 2020).",
        }
    ]
    assert "conclusion" not in pack
    assert pack["references_markdown"] == ref_line
    assert pack["sources"] == []
    assert "Smith (2020)" in pack["plain_citations"]
    assert "(Smith, 2020)" in pack["plain_citations"]
    assert "Smith (2020)" in body["plain_citations"]
    assert "(Smith, 2020)" in body["plain_citations"]


def test_load_stage10_pack_ignores_open_and_noted_cover_conclusions(
    workspace: Path,
) -> None:
    """Cover sentences for open and noted conclusions do not fill an empty pack conclusion."""
    assert callable(_reference_lines_from_docx)

    _write_brief()
    seq = open_sequence(ESSAY)
    _clear_saved_pack(seq)

    source_path = _stage_docx_path(seq)
    legacy_pack = {
        "essay_id": seq,
        "title": "Supply chain report",
        "assessment": "Supply chain report",
        "referencing": "harvard",
        "conclusion": "open",
        "sections": [{"heading": "Body", "body": "Plain text without fields."}],
        "sources": [],
    }
    report = {
        "title": "Supply chain report",
        "word_count": {"counted": 4, "stated": 200},
        "sections": legacy_pack["sections"],
        "figures": [],
        "tables": [],
        "sources": [],
    }
    write_docx(seq, legacy_pack, report, source_path)

    doc = Document(str(source_path))
    first_heading = next(
        p for p in doc.paragraphs if p.style is not None and p.style.name.startswith("Heading")
    )
    open_para = doc.add_paragraph("Conclusion: open — not a settled finding")
    first_heading._p.addprevious(open_para._p)
    doc.save(str(source_path))

    body: dict[str, Any] = {}
    pack, pack_path, _saved_state, _ref_count = _load_stage10_pack(seq, source_path, body)
    assert pack is not None
    assert pack_path == "read_paragraphs"
    assert "conclusion" not in pack

    open_para.text = "Conclusion: noted"
    doc.save(str(source_path))

    noted_body: dict[str, Any] = {}
    noted_pack, noted_path, _saved_state, _ref_count = _load_stage10_pack(
        seq, source_path, noted_body
    )
    assert noted_pack is not None
    assert noted_path == "read_paragraphs"
    assert "conclusion" not in noted_pack


def test_load_stage10_pack_still_uses_read_citation_fields_when_fields_exist(
    workspace: Path,
) -> None:
    """Files with citation fields still recover via read_citation_fields by saved id."""
    _write_brief()
    seq = open_sequence(ESSAY)
    _clear_saved_pack(seq)

    docx_bytes = render_word(
        {
            "title": "Supply chain report",
            "sections": [{"heading": "## Analysis", "paragraphs": ["Claim [@S3, p. 12]."]}],
        },
        [{"source_id": "S3", "author": "Smith, A.", "year": "2020", "title": "First"}],
        {"module": ESSAY, "assignment_title": "Supply chain report"},
    )
    source_path = _stage_docx_path(seq)
    source_path.write_bytes(docx_bytes)

    write_json(
        work_dir(seq) / "sources.json",
        {
            "written": True,
            "entries": [
                {"source_id": "S3", "author": "Other, Z.", "year": "1999", "title": "Swapped"},
                {"source_id": "S9", "author": "Smith, A.", "year": "2020", "title": "First"},
            ],
            "short_ids_issued": 2,
        },
        mkdir=True,
    )

    body: dict[str, Any] = {}
    pack, pack_path, _saved_state, _ref_count = _load_stage10_pack(seq, source_path, body)
    assert pack is not None
    assert pack_path == "read_citation_fields"
    assert pack["sections"] == [{"heading": "Analysis", "body": "Claim [@S3, p. 12]."}]
    assert "@S9" not in pack["sections"][0]["body"]


def test_read_paragraphs_word_count_recovery_includes_reference_words(workspace: Path) -> None:
    """Word-count recovery check includes reference-line words for read_paragraphs."""
    _write_brief()
    seq = open_sequence(ESSAY)
    _clear_saved_pack(seq)

    doc = Document()
    doc.add_paragraph("Supply chain report")
    doc.add_heading("Analysis", level=1)
    # 7 body words (below the 10-word minimum without reference words)
    doc.add_paragraph("Short prose cites one study (Smith, 2020).")
    doc.add_heading("References", level=1)
    # 6 reference words -> 13 total words, inside 10-500 band
    doc.add_paragraph("Smith, A. (2020) Corridor evidence study.")
    source_path = _stage_docx_path(seq)
    doc.save(str(source_path))

    body: dict[str, Any] = {}
    pack, pack_path, saved_pack_state, existing_ref_lines = _load_stage10_pack(
        seq, source_path, body
    )
    assert pack is not None
    assert pack_path == "read_paragraphs"

    prepared, stopped = late_chain._stage10_manifest(
        seq,
        body=body,
        pack=pack,
        pack_path=pack_path,
        saved_pack_state=saved_pack_state,
        existing_ref_lines=existing_ref_lines,
    )
    assert stopped is None
    assert prepared is not None

    gated, gate_stopped = late_chain._stage10_gate(
        seq,
        source=source_path,
        body=body,
        prepared=prepared,
    )
    assert gate_stopped is None
    assert gated is not None


def test_dead_docx_pack_recovery_functions_are_removed() -> None:
    """_pack_from_docx, _finish_recovered_pack, and _source_for_reference_line are gone."""
    assert not hasattr(late_chain, "_pack_from_docx")
    assert not hasattr(late_chain, "_finish_recovered_pack")
    assert not hasattr(late_chain, "_source_for_reference_line")
    assert callable(_reference_lines_from_docx)


def test_reviewed_word_file_with_no_conclusion_still_delivers_and_saved_draft_omits_noted(
    workspace: Path, monkeypatch, tmp_path: Path
) -> None:
    """Stage 10 delivers a reviewed file with no cover conclusion, and saved draft omits noted."""
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(tmp_path / "Documents"))
    _write_brief()
    seq = open_sequence(ESSAY)
    _clear_saved_pack(seq)

    from essay_writer.brief.assignment_gate import remember_registration

    remember_registration(seq, "123456")

    source_path = _stage_docx_path(seq)
    legacy_pack = {
        "essay_id": seq,
        "title": "Supply chain report",
        "assessment": "Supply chain report",
        "referencing": "harvard",
        "sections": [{"heading": "Body", "body": "Plain text without fields (Smith, 2020)."}],
        "sources": [
            {"id": "src-smith", "author": "Smith, A.", "year": "2020", "title": "Corridor study"}
        ],
        "references_markdown": "Smith, A. (2020) Corridor study.",
    }
    report = {
        "title": "Supply chain report",
        "word_count": {"counted": 12, "stated": 200},
        "sections": legacy_pack["sections"],
        "figures": [],
        "tables": [],
        "sources": legacy_pack["sources"],
    }
    write_docx(seq, legacy_pack, report, source_path)
    before = source_path.read_bytes()
    plant_review_word_hash(seq, source_path)

    body: dict[str, Any] = {}
    pack, pack_path, _saved_state, _ref_count = _load_stage10_pack(seq, source_path, body)
    assert pack is not None
    assert pack_path == "read_paragraphs"
    assert "conclusion" not in pack

    result = write_stage10(seq)
    assert result["ok"] is True, result
    assert result["pack_path"] == "read_paragraphs"
    assert result["sequence_written"] is True
    assert source_path.read_bytes() == before

    monkeypatch.setattr(
        "essay_writer.word.saved_draft.saved_first_draft_text", lambda _eid: "First draft body."
    )
    saved_draft_pack = _pack_from_saved_draft(seq)
    assert saved_draft_pack is not None
    assert "conclusion" not in saved_draft_pack
