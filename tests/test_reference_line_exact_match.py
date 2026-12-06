"""Tests that `_source_for_reference_line` matches only exact written reference lines."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from helpers import ESSAY, open_sequence, write_upload

from essay_writer import late_chain
from essay_writer.late_chain import (
    _load_stage10_pack,
    _pack_from_docx,
    _reference_lines_from_docx,
    _source_for_reference_line,
    copy_final_word,
)
from essay_writer.paths import essay_dir, work_dir
from essay_writer.records import write_json
from essay_writer.state import load_state, save_state
from essay_writer.word import write_docx

LINE = "Smith, A. (2020) Corridor evidence."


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


def _write_citation_list(seq: str, entries: list[dict[str, Any]], *, written: bool = True) -> None:
    write_json(
        work_dir(seq) / "sources.json",
        {"written": written, "entries": entries, "short_ids_issued": len(entries)},
        mkdir=True,
    )


def test_source_for_reference_line_does_not_guess_from_upload_surname_and_year(
    workspace: Path,
) -> None:
    """An upload matching surname and year does not match when the reference line is unlisted."""
    _write_brief()
    seq = open_sequence(ESSAY)
    write_upload(
        workspace,
        ESSAY,
        "smith.md",
        "Smith, A. (2020) Corridor evidence in practice.\nCorridor delays matter.\n",
    )

    assert not hasattr(late_chain, "_REFERENCE_AUTHOR_YEAR")
    assert _source_for_reference_line(seq, LINE) is None


def test_source_for_reference_line_matches_only_exact_written_citation_list_entry(
    workspace: Path,
) -> None:
    """Exact written reference lines return their source_id; near matches return None."""
    _write_brief()
    seq = open_sequence(ESSAY)
    write_upload(
        workspace,
        ESSAY,
        "smith.md",
        "Smith, A. (2020) Other paper.\nCorridor delays matter.\n",
    )

    # Different reference string containing Smith and 2020 does not match.
    _write_citation_list(
        seq,
        [
            {
                "source_id": "S3",
                "author": "Smith, A.",
                "year": "2020",
                "title": "Other paper",
                "reference": "Smith, A. (2020) Other paper.",
                "locator": f"uploads/{ESSAY}/smith.md",
            }
        ],
    )
    assert _source_for_reference_line(seq, LINE) is None

    # Prefix-matching reference string with extra trailing text does not match.
    _write_citation_list(
        seq,
        [
            {
                "source_id": "S3",
                "author": "Smith, A.",
                "year": "2020",
                "title": "Corridor evidence",
                "reference": "Smith, A. (2020) Corridor evidence. Extra sentence follows.",
                "locator": f"uploads/{ESSAY}/smith.md",
            }
        ],
    )
    assert _source_for_reference_line(seq, LINE) is None

    # Exact reference string in an unwritten citation list (written=False) does not match.
    _write_citation_list(
        seq,
        [
            {
                "source_id": "S3",
                "author": "Smith, A.",
                "year": "2020",
                "title": "Corridor evidence",
                "reference": LINE,
                "locator": f"uploads/{ESSAY}/smith.md",
            }
        ],
        written=False,
    )
    assert _source_for_reference_line(seq, LINE) is None

    # Exact written reference line matches and returns that entry's source_id.
    _write_citation_list(
        seq,
        [
            {
                "source_id": "S3",
                "author": "Smith, A.",
                "year": "2020",
                "title": "Corridor evidence",
                "reference": LINE,
                "locator": f"uploads/{ESSAY}/smith.md",
            }
        ],
    )
    matched = _source_for_reference_line(seq, LINE)
    assert matched is not None
    assert matched["id"] == "S3"


def test_pack_from_docx_and_old_helpers_stay_for_no_field_files(workspace: Path) -> None:
    """Files with no citation fields still recover via _pack_from_docx with noted default."""
    assert callable(_pack_from_docx)
    assert callable(_reference_lines_from_docx)
    assert callable(_source_for_reference_line)
    assert callable(copy_final_word)

    _write_brief()
    seq = open_sequence(ESSAY)
    state = load_state(seq)
    state["saved_pack"] = None
    save_state(seq, state)

    source_path = work_dir(seq) / "output" / f"{seq}.docx"
    source_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_pack = {
        "essay_id": seq,
        "title": "Supply chain report",
        "assessment": "Supply chain report",
        "referencing": "harvard",
        "sections": [{"heading": "Body", "body": "Legacy prose (Smith, 2020)."}],
        "sources": [
            {"id": "src-smith", "author": "Smith, A.", "year": "2020", "title": "Corridor evidence"}
        ],
        "references_markdown": LINE,
    }
    report = {
        "title": "Supply chain report",
        "word_count": {"counted": 6, "stated": 200},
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
    assert pack["conclusion"] == "noted"
