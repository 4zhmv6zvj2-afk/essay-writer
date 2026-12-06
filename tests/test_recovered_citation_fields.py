"""Tests for stage 10 recovery of Word files through `read_citation_fields`."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from docx import Document
from helpers import ESSAY, open_sequence, plant_review_word_hash

from essay_writer.brief_contract import remember_registration
from essay_writer.late_chain import (
    _load_stage10_pack,
    _pack_from_docx,
    _reference_lines_from_docx,
    _source_for_reference_line,
    copy_final_word,
    write_stage10,
)
from essay_writer.paths import essay_dir, work_dir
from essay_writer.records import write_json
from essay_writer.state import load_state, save_state
from essay_writer.word import render_word, write_docx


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


def _save_citation_entries(seq: str, entries: list[dict[str, Any]]) -> None:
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


def test_load_stage10_pack_recovers_render_word_fields_by_saved_id_not_visible_name(
    workspace: Path,
) -> None:
    """_load_stage10_pack uses read_citation_fields and ignores visible names."""
    _write_brief()
    seq = open_sequence(ESSAY)
    _clear_saved_pack(seq)

    render_sources = [
        {
            "source_id": "S3",
            "author": "Smith, A.",
            "year": "2020",
            "title": "Corridor evidence",
        }
    ]
    draft = {
        "title": "Supply chain report",
        "sections": [
            {
                "heading": "## Analysis",
                "paragraphs": ["Visible prose stays intact [@S3, p. 12]."],
            },
            {
                "heading": "## Conclusion",
                "paragraphs": ["Final line stays intact."],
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

    # Swap metadata on S3 and introduce S9 with Smith, A. (2020) so visible text
    # matches S9, while the hidden field id matches S3.
    _save_citation_entries(
        seq,
        [
            {
                "source_id": "S3",
                "author": "Different, Z.",
                "year": "1999",
                "title": "Unrelated study",
                "reference": "Different, Z. (1999) Unrelated study.",
            },
            {
                "source_id": "S9",
                "author": "Smith, A.",
                "year": "2020",
                "title": "Corridor evidence",
                "reference": "Smith, A. (2020) Corridor evidence.",
            },
        ],
    )

    body: dict[str, Any] = {}
    pack, pack_path, saved_pack_state, _ref_count = _load_stage10_pack(seq, source_path, body)

    assert pack is not None
    assert saved_pack_state == "null"
    assert pack_path != "pack_from_docx"
    assert body["pack_path"] == pack_path
    assert pack.get("conclusion") == "noted"
    headings = [section["heading"] for section in pack["sections"]]
    assert headings == ["Analysis", "Conclusion"]
    assert pack["sections"][0]["body"] == "Visible prose stays intact [@S3, p. 12]."
    assert pack["sections"][1]["body"] == "Final line stays intact."
    assert "@S9" not in pack["sections"][0]["body"]


def test_load_stage10_pack_lists_plain_citations_and_unmatched_fields_without_markers(
    workspace: Path,
) -> None:
    """Plain citation-like text and non-unique/missing field ids are listed, not marked."""
    _write_brief()
    seq = open_sequence(ESSAY)
    _clear_saved_pack(seq)

    render_sources = [
        {"source_id": "S3", "author": "Smith, A.", "year": "2020", "title": "Kept"},
        {"source_id": "S4", "author": "Jones, B.", "year": "2021", "title": "Duplicated"},
        {"source_id": "S8", "author": "Lee, C.", "year": "2019", "title": "Removed"},
    ]
    draft = {
        "title": "Supply chain report",
        "sections": [
            {
                "heading": "## Findings",
                "paragraphs": [
                    "Matched claim [@S3, p. 12].",
                    "Plain claim (Smith, 2020).",
                    "Missing id claim [@S8].",
                    "Duplicate id claim [@S4].",
                ],
            }
        ],
    }
    docx_bytes = render_word(
        draft,
        render_sources,
        {"module": ESSAY, "assignment_title": "Supply chain report"},
    )
    source_path = _stage_docx_path(seq)
    source_path.write_bytes(docx_bytes)

    # Keep S3 unique, duplicate S4, omit S8.
    _save_citation_entries(
        seq,
        [
            {"source_id": "S3", "author": "Smith, A.", "year": "2020", "title": "Kept"},
            {"source_id": "S4", "author": "Jones, B.", "year": "2021", "title": "Duplicated 1"},
            {"source_id": "S4", "author": "Jones, B.", "year": "2021", "title": "Duplicated 2"},
        ],
    )

    body: dict[str, Any] = {}
    pack, _pack_path, _saved_state, _ref_count = _load_stage10_pack(seq, source_path, body)

    assert pack is not None
    recovered_text = "\n".join(section["body"] for section in pack["sections"])
    assert "Matched claim [@S3, p. 12]." in recovered_text
    assert "Plain claim (Smith, 2020)." in recovered_text
    assert "@S8" not in recovered_text
    assert "@S4" not in recovered_text
    assert "[@Smith" not in recovered_text

    assert "(Smith, 2020)" in pack["plain_citations"]
    assert "(Smith, 2020)" in body["plain_citations"]
    assert "S8" in pack["unmatched_fields"]
    assert "S4" in pack["unmatched_fields"]
    assert "S8" in body["unmatched_fields"]
    assert "S4" in body["unmatched_fields"]


def test_word_file_without_citation_fields_still_uses_pack_from_docx_and_copy_delivery(
    workspace: Path, monkeypatch, tmp_path: Path
) -> None:
    """Files with no citation fields keep pack_from_docx, old helpers, and hash-matched copy."""
    assert callable(_pack_from_docx)
    assert callable(_reference_lines_from_docx)
    assert callable(_source_for_reference_line)

    _write_brief()
    seq = open_sequence(ESSAY)
    _clear_saved_pack(seq)
    remember_registration(seq, "123456")

    source_path = _stage_docx_path(seq)
    legacy_pack = {
        "essay_id": seq,
        "title": "Supply chain report",
        "assessment": "Supply chain report",
        "referencing": "harvard",
        "conclusion": "noted",
        "sections": [
            {"heading": "Body", "body": "Legacy prose with plain citation (Smith, 2020)."}
        ],
        "sources": [
            {
                "id": "src-smith",
                "author": "Smith, A.",
                "year": "2020",
                "title": "Corridor evidence",
            }
        ],
        "references_markdown": "Smith, A. (2020) Corridor evidence.",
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

    body: dict[str, Any] = {}
    pack, pack_path, _saved_state, _ref_count = _load_stage10_pack(seq, source_path, body)
    assert pack is not None
    assert pack_path == "read_paragraphs"
    assert body["pack_path"] == "read_paragraphs"
    assert pack["sections"][0]["body"] == "Legacy prose with plain citation (Smith, 2020)."

    # copy_final_word and write_stage10 still copy reviewed files byte-for-byte when hash matches.
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(tmp_path / "Documents"))
    before_bytes = source_path.read_bytes()
    plant_review_word_hash(seq, source_path)
    copied = copy_final_word(seq, source_path)
    assert copied["ok"] is True, copied
    assert Path(copied["sequence_final"]).read_bytes() == before_bytes

    result = write_stage10(seq)
    assert result["ok"] is True, result
    assert result["pack_path"] == "read_paragraphs"
    assert hashlib.sha256(source_path.read_bytes()).hexdigest() == (
        hashlib.sha256(before_bytes).hexdigest()
    )
    assert Document(str(source_path)).paragraphs


def test_write_stage10_recovers_render_word_file_and_delivers_reviewed_copy(
    workspace: Path, monkeypatch, tmp_path: Path
) -> None:
    """Stage 10 recovers a render_word file via read_citation_fields and copies it unchanged."""
    _write_brief()
    seq = open_sequence(ESSAY)
    _clear_saved_pack(seq)
    remember_registration(seq, "123456")

    sources = [
        {
            "source_id": "doi:10.1000/strait",
            "short_id": "S3",
            "author": "Smith, A.",
            "year": "2020",
            "title": "Corridor evidence",
            "reference": "Smith, A. (2020) Corridor evidence. Available at: doi:10.1000/strait.",
        },
        {
            "source_id": "doi:10.1000/port",
            "short_id": "S7",
            "author": "Jones, B.",
            "year": "2021",
            "title": "Port capacity",
            "reference": "Jones, B. (2021) Port capacity. Available at: doi:10.1000/port.",
        },
    ]
    _save_citation_entries(seq, sources)

    draft = {
        "title": "Supply chain report",
        "sections": [
            {
                "heading": "## Evidence [@S3]",
                "paragraphs": ["Combined claim [@S3, p. 12; @S7] in one sentence."],
            }
        ],
    }
    docx_bytes = render_word(
        draft,
        sources,
        {
            "module": ESSAY,
            "module_title": "Corridor Practice",
            "assignment_title": "Supply chain report",
            "registration_number": "123456",
            "title_page": {"registration": True},
        },
    )
    source_path = _stage_docx_path(seq)
    source_path.write_bytes(docx_bytes)

    body: dict[str, Any] = {}
    pack, pack_path, _saved_state, _ref_count = _load_stage10_pack(seq, source_path, body)
    assert pack is not None
    assert pack_path == "read_citation_fields"
    assert pack["sections"] == [
        {
            "heading": "Evidence [@S3]",
            "body": "Combined claim [@S3, p. 12; @S7] in one sentence.",
        }
    ]

    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(tmp_path / "Documents"))
    before_bytes = source_path.read_bytes()
    plant_review_word_hash(seq, source_path)

    result = write_stage10(seq)
    assert result["ok"] is True, result
    assert result["pack_path"] == "read_citation_fields"
    assert result["sequence_written"] is True
    assert source_path.read_bytes() == before_bytes
    final_copy = source_path.parent / f"{ESSAY}-10" / f"{ESSAY}-final.docx"
    assert final_copy.read_bytes() == before_bytes
