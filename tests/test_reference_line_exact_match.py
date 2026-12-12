"""Tests that stage 10 no-field recovery does not populate sources from reference lines."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from helpers import ESSAY, open_sequence, write_upload

from essay_writer.stages import late_chain
from essay_writer.stages.late_chain import (
    _load_stage10_pack,
    _reference_lines_from_docx,
    copy_final_word,
)
from essay_writer.word.word import write_docx
from essay_writer.workspace.paths import essay_dir, work_dir
from essay_writer.workspace.records import write_json
from essay_writer.workspace.state import load_state, save_state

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


def test_no_field_recovery_keeps_empty_sources_and_drops_old_reference_matchers(
    workspace: Path,
) -> None:
    """No-field recovery keeps printed reference lines without matching sources or old helpers."""
    assert not hasattr(late_chain, "_pack_from_docx")
    assert not hasattr(late_chain, "_finish_recovered_pack")
    assert not hasattr(late_chain, "_source_for_reference_line")
    assert callable(_reference_lines_from_docx)
    assert callable(copy_final_word)

    _write_brief()
    seq = open_sequence(ESSAY)
    state = load_state(seq)
    state["saved_pack"] = None
    save_state(seq, state)
    write_upload(
        workspace,
        ESSAY,
        "smith.md",
        "Smith, A. (2020) Corridor evidence.\nCorridor delays matter.\n",
    )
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
    assert "conclusion" not in pack
    assert pack["references_markdown"] == LINE
    assert pack["sources"] == []
