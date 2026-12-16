"""Regression tests for PR 3 (fix/word-pipeline-p0s) across src/essay_writer/word/."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Inches
from helpers import (
    ESSAY,
    open_sequence,
)

from essay_writer.research import saved_sources
from essay_writer.word import (
    docx_primitives,
    essay_draft,
    render,
)
from essay_writer.workspace.durable import write_json
from essay_writer.workspace.paths import essay_dir, work_dir

QUESTION = "How do maritime chokepoints constrain corridor throughput?"


def _write_brief(module: str = ESSAY, body: str | None = None) -> None:
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    text = body or (
        f"Module code: {module}\nGenre: report\nQuestion: {QUESTION}\nLength: 200 words.\n"
    )
    (folder / "brief.md").write_text(text, encoding="utf-8")


def _extract_citation_instrs(doc: Document) -> list[str]:
    instrs: list[str] = []
    for el in doc.element.body.iter(qn("w:instrText")):
        if el.text and "CITATION" in el.text.upper():
            instrs.append(el.text.strip())
    return instrs


# ---------------------------------------------------------------------------
# 3. Visual figure/table label citations
# ---------------------------------------------------------------------------


def test_visual_label_citations_render_as_fields_and_appear_in_references(
    workspace: Path,
) -> None:
    """@S markers in figure/table labels render as Harvard CITATION fields and appear in References."""
    _write_brief()
    sources = [
        {
            "source_id": "doi:10.1000/body",
            "id": "doi:10.1000/body",
            "short_id": "S1",
            "author": "Adams, A.",
            "year": "2020",
            "title": "Body study",
            "container": "Journal One",
        },
        {
            "source_id": "doi:10.1000/fig",
            "id": "doi:10.1000/fig",
            "short_id": "S2",
            "author": "Brown, B.",
            "year": "2021",
            "title": "Figure label study",
            "container": "Journal Two",
        },
        {
            "source_id": "doi:10.1000/tbl",
            "id": "doi:10.1000/tbl",
            "short_id": "S3",
            "author": "Clark, C.",
            "year": "2022",
            "title": "Table label study",
            "container": "Journal Three",
        },
    ]
    draft = {
        "title": "Visual Citations",
        "sections": [{"heading": "Findings", "paragraphs": ["Main finding [@S1]."]}],
        "figures": [{"label": "Figure 1. Corridor trend [@S2]"}],
        "tables": [
            {
                "label": "Table 1. Summary matrix [@S3]",
                "headers": ["Metric", "Value"],
                "rows": [["Delay", "Low"]],
            }
        ],
    }

    docx_bytes = render.render_word(draft, sources, {"module_code": ESSAY})
    doc = Document(io.BytesIO(docx_bytes))
    all_text = "\n".join(p.text for p in doc.paragraphs)
    assert "[@S2]" not in all_text
    assert "[@S3]" not in all_text
    assert "Figure 1. Corridor trend (Brown, 2021)" in all_text
    assert "Table 1. Summary matrix (Clark, 2022)" in all_text
    instrs = _extract_citation_instrs(doc)
    assert any("doi:10.1000/fig" in i for i in instrs)
    assert any("doi:10.1000/tbl" in i for i in instrs)
    ref_paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    ref_slice = ref_paras[ref_paras.index("References") + 1 :]
    assert any("Brown, B. (2021)" in line for line in ref_slice)
    assert any("Clark, C. (2022)" in line for line in ref_slice)


# ---------------------------------------------------------------------------
# 4. OOXML .docx reader hardening
# ---------------------------------------------------------------------------


def test_ooxml_reader_hardening_reference_headings_and_bounded_read(tmp_path: Path) -> None:
    """open_docx_safe drops _read_docx_bytes and read_citation_fields stops at Reference List."""
    assert not hasattr(docx_primitives, "_read_docx_bytes")

    doc = Document()
    doc.add_paragraph("Live text discussing reference list conventions.")
    doc.add_heading("Reference List", level=1)
    doc.add_paragraph("Smith, J. (2020) Corridor evidence.")
    sample_path = tmp_path / "hardened.docx"
    doc.save(sample_path)

    read_fields = render.read_citation_fields(sample_path, [])
    assert not any("Corridor evidence" in p for p in read_fields.paragraphs)
    assert any("reference list conventions" in p for p in read_fields.paragraphs)


# ---------------------------------------------------------------------------
# 5. essay_draft.py Stage 4a/4b & reconciliation fixes
# ---------------------------------------------------------------------------


def test_deliver_saved_sources_short_circuits_on_ship_4a_refusal(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """deliver_saved_sources returns False and does not call ship_4b when ship_4a refuses."""
    seq = open_sequence()
    monkeypatch.setattr(
        essay_draft,
        "bibliography_sources",
        lambda _eid: [{"id": "s1", "author": "Smith, J.", "year": "2020", "annotation": "stub"}],
    )
    monkeypatch.setattr(
        essay_draft,
        "ship_4a",
        lambda _eid, _sources, _notes: {
            "ok": False,
            "refused": "annotation-prose",
            "reason": "stub",
            "wrote": False,
        },
    )
    called_4b: list[str] = []

    def forbid_4b(eid: str, *_a: Any, **_kw: Any) -> dict[str, Any]:
        called_4b.append(eid)
        return {}

    monkeypatch.setattr(essay_draft, "ship_4b", forbid_4b)
    assert essay_draft.deliver_saved_sources(seq) is False
    assert called_4b == []


def test_append_citation_preserves_harvard_italics_hanging_indent_dedup_and_batches(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_append_citation preserves hanging indent + italics + dedup, and _refresh_4a batches in one pass."""
    seq = open_sequence()
    annotation = work_dir(seq) / "output" / essay_draft.ANNOTATION_NAME
    paper1 = {
        "id": "p1",
        "author": "Smith, J.",
        "year": "2020",
        "title": "Chokepoints and crude",
        "container": "Maritime Policy Journal",
        "volume": "12",
        "issue": "2",
        "pages": "10-20",
    }
    paper2 = {
        "id": "p2",
        "author": "Jones, A.",
        "year": "2021",
        "title": "Port delays",
        "container": "Transport Economics Review",
        "volume": "8",
        "issue": "1",
        "pages": "5-15",
    }
    from essay_writer.citations.camp_cite_adapter import format_reference_for_style

    essay_draft.write_annotation_docx(
        annotation,
        [{"parts": list(format_reference_for_style(paper1)[1]), "paragraph": None}],
        empty_note="None.",
    )

    open_calls = 0
    save_calls = 0
    real_open = docx_primitives.open_docx_safe
    real_save = essay_draft.save_docx

    def spy_open(src: Any) -> Any:
        nonlocal open_calls
        open_calls += 1
        return real_open(src)

    def spy_save(path: Path, document: Any) -> None:
        nonlocal save_calls
        save_calls += 1
        real_save(path, document)

    monkeypatch.setattr(docx_primitives, "open_docx_safe", spy_open)
    monkeypatch.setattr(essay_draft, "save_docx", spy_save)

    # Batch append duplicate paper1 + new paper2 + duplicate paper2 -> single open & single save.
    essay_draft._append_citations(seq, annotation, [paper1, paper2, paper2])
    assert open_calls == 1
    assert save_calls == 1

    doc = Document(str(annotation))
    body_paras = [p for p in doc.paragraphs if p.text.strip() and p.style.name == "Normal"]
    assert len(body_paras) == 2
    appended = body_paras[1]
    assert appended.paragraph_format.left_indent == Inches(0.5)
    assert appended.paragraph_format.first_line_indent == Inches(-0.5)
    assert any(r.italic is True and "Transport Economics Review" in r.text for r in appended.runs)

    # Calling _append_citation again for paper2 must be a no-op (no duplicate, no extra save).
    essay_draft._append_citation(seq, annotation, paper2)
    assert save_calls == 1


def test_ship_4b_does_not_record_missing_reuse_note_path_when_prose_is_none(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When a previously saved review .md is missing on disk and prose is None, ship_4b omits it from notes."""
    seq = open_sequence()
    missing_rel = f"Essay-writer/{ESSAY}/versions/1/output/reviews/smith.md"
    write_json(
        work_dir(seq) / "sources.json",
        {
            "written": True,
            "entries": [
                {
                    "source_id": "p1",
                    "short_id": "S1",
                    "author": "Smith, J.",
                    "year": "2020",
                    "title": "Chokepoints",
                    "locator": f"uploads/{ESSAY}/smith.md",
                    "note": missing_rel,
                }
            ],
        },
        mkdir=True,
    )
    captured_notes: dict[str, str] = {}
    real_receive = saved_sources.receive_sources

    def spy_receive(eid: str, srcs: list[dict[str, Any]], notes: dict[str, str]) -> dict[str, Any]:
        captured_notes.update(notes)
        return real_receive(eid, srcs, notes)

    monkeypatch.setattr(saved_sources, "receive_sources", spy_receive)
    monkeypatch.setattr("essay_writer.research.min_sources.draft_block", lambda _eid: None)

    result = essay_draft.ship_4b(
        seq,
        [
            {
                "id": "p1",
                "author": "Smith, J.",
                "year": "2020",
                "title": "Chokepoints",
                "locator": f"uploads/{ESSAY}/smith.md",
            }
        ],
        None,
    )
    assert "p1" not in captured_notes
    assert result["reviews"] == []


# ---------------------------------------------------------------------------
# 6. render_word references_markdown parity
# ---------------------------------------------------------------------------


def test_render_word_emits_references_markdown_on_markerless_draft(workspace: Path) -> None:
    """render_word emits references_markdown on marker-less drafts so .docx matches preview."""
    ref_line = "Smith, J. (2020) 'Chokepoints and crude', Maritime Policy, 12(1), pp. 10-20."
    draft = {
        "title": "Markerless Report",
        "sections": [{"heading": "Overview", "paragraphs": ["Summary prose without markers."]}],
        "references_markdown": ref_line,
    }
    data = render.render_word(draft, [], {"module_code": ESSAY})
    doc = Document(io.BytesIO(data))
    paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    assert "References" in paras
    ref_idx = paras.index("References")
    assert paras[ref_idx + 1 :] == [ref_line]


# ---------------------------------------------------------------------------
# 7. Hot-path redundant I/O elimination (spy counters)
# ---------------------------------------------------------------------------


def test_ship_4b_loads_sources_json_once_before_loop(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ship_4b loads stored sources.json once before looping over 5 sources."""
    _write_brief(ESSAY, f"Module code: {ESSAY}\nGenre: report\nQuestion: {QUESTION}\n")
    seq = open_sequence()
    locator = f"uploads/{ESSAY}/paper1.pdf"
    five_entries = [
        {
            "source_id": f"src-{i}",
            "short_id": f"S{i}",
            "author": f"Author{i}, A.",
            "year": "2020",
            "title": f"Study {i}",
            "locator": locator,
            "note": f"Essay-writer/{ESSAY}/versions/1/output/reviews/p{i}.md",
            "usable": True,
            "reference": f"Author{i}, A. (2020) Study {i}.",
        }
        for i in range(1, 6)
    ]
    write_json(
        work_dir(seq) / "sources.json",
        {"written": True, "entries": five_entries, "short_ids_issued": 5},
        mkdir=True,
    )
    raw_reads = 0
    real_raw = saved_sources._raw

    def spy_raw(eid: str) -> dict[str, Any]:
        nonlocal raw_reads
        raw_reads += 1
        return real_raw(eid)

    monkeypatch.setattr(saved_sources, "_raw", spy_raw)
    monkeypatch.setattr("essay_writer.research.min_sources.draft_block", lambda _eid: None)
    monkeypatch.setattr(
        saved_sources,
        "receive_sources",
        lambda _eid, _s, _n: {"written": True, "entries": five_entries, "already": []},
    )
    monkeypatch.setattr(saved_sources, "writer_sources_lines", lambda _eid: [])
    monkeypatch.setattr(saved_sources, "student_list_text", lambda _eid: "")
    essay_draft.ship_4b(
        seq,
        [
            {
                "id": f"src-{i}",
                "author": f"Author{i}, A.",
                "year": "2020",
                "title": f"Study {i}",
                "locator": locator,
            }
            for i in range(1, 6)
        ],
        None,
    )
    assert raw_reads == 1
