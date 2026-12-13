"""Regression tests for source lifecycle and Stage 9 Harvard reference alignment.

Covers four coupled lifecycle bugs:
1. Stage 9 clear_reference_findings aligns with Stage 10 so uncited, unlisted
   sources in sources.json do not block, while cited-in-body sources missing a
   reference line and malformed listed references still fail.
2. Roll-forward drop and replace prune the dropped paper from the child
   sequence's sources.json, state.json['research'], and copied review notes
   while leaving shared uploads/ PDFs and parent records untouched.
3. saved_sources.receive_sources deduplicates by normalized locator/DOI and
   never appends orphan blank bare-locator placeholders from stale summary rows.
4. saved_sources.receive_sources enriches previously empty bibliographic fields
   on an existing frozen entry and rebuilds its reference without overwriting
   populated conflicting fields, copying unverified model fields, or breaking
   stored-record conflict checks.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from docx import Document
from helpers import ESSAY, add_citation_field, open_sequence, write_upload

from essay_writer.citations.harvard import format_reference
from essay_writer.citations.harvard._docx import _parse_citation_ids
from essay_writer.research.saved_sources import (
    all_gathered,
    load_citation_list,
    receive_sources,
    uncovered_notes,
)
from essay_writer.stages.stage_run import essay_stage
from essay_writer.word.reference_gates import (
    check_writer_references,
    clear_review_references,
)
from essay_writer.word.review import essay_review
from essay_writer.workspace.paths import (
    essay_dir,
    relative,
    sequence_dir,
    work_dir,
)
from essay_writer.workspace.projects import essay_sequence_new
from essay_writer.workspace.state import load_state, save_state

MODULE = ESSAY
PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
QUESTION = "How do coastal barriers constrain urban flood risk?"
CONSTITUTION = f"This is a report. {QUESTION}"


def _write_brief(module: str = MODULE) -> None:
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        f"Genre: report\nQuestion: {QUESTION}\n",
        encoding="utf-8",
    )


def _write_note(seq: str, name: str, prose: str = "Critical note.\n") -> str:
    folder = work_dir(seq) / "output" / "reviews"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.md"
    path.write_text(prose, encoding="utf-8")
    return relative(path)


def _journal_source(
    workspace: Path,
    index: int,
    *,
    module: str = MODULE,
) -> dict[str, str]:
    filename = f"paper-{index}.md"
    author = f"Author{index}, A."
    year = str(2010 + index)
    title = f"Coastal barrier study {index}"
    container = f"Journal of Coastal Studies {index}"
    volume = str(10 + index)
    issue = str((index % 4) + 1)
    pages = f"{index * 10 + 1}-{index * 10 + 9}"
    doi = f"10.1000/coastal.{index}"
    write_upload(
        workspace,
        module,
        filename,
        f"{author}\n{year}\n{title}\n{container}\n{volume}\n{issue}\n{pages}\n{doi}\n",
    )
    return {
        "id": f"src-{index}",
        "origin": "upload",
        "locator": f"uploads/{module}/{filename}",
        "author": author,
        "year": year,
        "title": title,
        "container": container,
        "volume": volume,
        "issue": issue,
        "pages": pages,
        "doi": doi,
    }


def _append_ref_paragraph(
    document: Document, source: dict[str, object], *, italic: bool = True
) -> None:
    para = document.add_paragraph()
    for chunk, is_italic in format_reference(source).runs:
        run = para.add_run(chunk)
        run.italic = bool(is_italic and italic)


def _write_cited_docx(
    path: Path,
    cited_sources: list[dict[str, object]],
    listed_sources: list[dict[str, object]],
    *,
    use_markers: bool = False,
    italic_map: dict[str, bool] | None = None,
    include_references_heading: bool = True,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    para = document.add_paragraph(CONSTITUTION + " ")
    for src in cited_sources:
        if use_markers:
            short_id = str(src.get("short_id") or "")
            para.add_run(f"[@{short_id}] ")
        else:
            sid = str(src.get("id") or src.get("source_id") or "")
            shown = str(src.get("in_text") or f"({src.get('author')}, {src.get('year')})")
            add_citation_field(para, f' CITATION "{sid}" ', shown)
            para.add_run(" ")
    if include_references_heading:
        document.add_heading("References", level=1)
        for src in listed_sources:
            sid = str(src.get("id") or src.get("source_id") or "")
            italic = True if italic_map is None else italic_map.get(sid, True)
            _append_ref_paragraph(document, src, italic=italic)
    document.save(str(path))


def _plant_saved_sources(
    seq: str,
    sources: list[dict[str, str]],
) -> list[dict[str, object]]:
    notes = {src["id"]: _write_note(seq, src["id"]) for src in sources}
    state = load_state(seq)
    state["research"] = {
        "summary": {"sources": list(sources)},
        "full": {"sources": list(sources)},
    }
    save_state(seq, state)
    presented = receive_sources(seq, list(sources), notes)
    return list(presented["entries"])


def _stored_sources_json(seq: str) -> dict[str, object]:
    return json.loads((work_dir(seq) / "sources.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Bug 1: Stage 9 Harvard reference alignment with Stage 10
# ---------------------------------------------------------------------------


def test_stage9_clears_when_uncited_unlisted_13th_source_sits_in_sources_json(
    workspace: Path,
) -> None:
    """An uncited, unlisted 13th source in sources.json must not block Stage 9."""
    _write_brief()
    seq = open_sequence()
    sources = [_journal_source(workspace, idx) for idx in range(1, 14)]
    entries = _plant_saved_sources(seq, sources)
    assert len(entries) == 13

    used_twelve = entries[:12]
    word_path = work_dir(seq) / "output" / f"{seq}.docx"
    _write_cited_docx(word_path, used_twelve, used_twelve, use_markers=False)

    cleared = clear_review_references(seq, word_path, seat="reviewer")
    assert cleared["ok"] is True, cleared
    assert cleared["cleared"] is True, cleared
    assert cleared["misses"] == []
    assert check_writer_references(seq, word_path) is None

    preview = essay_review(seq, "9", "PASS", "preview", constitution=CONSTITUTION)
    assert preview["ok"] is True, preview


def test_stage9_and_stage10_refuse_body_cited_source_missing_reference_line(
    workspace: Path,
) -> None:
    """A source cited in the essay body (CITATION field or marker) without a reference line fails."""
    _write_brief()
    seq = open_sequence()
    sources = [_journal_source(workspace, 1), _journal_source(workspace, 2)]
    entries = _plant_saved_sources(seq, sources)

    # Case A: Word CITATION field in body for src-2, References only lists src-1.
    field_doc = work_dir(seq) / "output" / f"{seq}.docx"
    _write_cited_docx(field_doc, entries, [entries[0]], use_markers=False)

    stage9_field = clear_review_references(seq, field_doc, seat="reviewer")
    assert stage9_field["ok"] is False
    assert stage9_field["cleared"] is False
    assert stage9_field["refused"] == "harvard-references"
    assert any(item["code"] == "source-line" for item in stage9_field["misses"])

    stage10_field = check_writer_references(seq, field_doc)
    assert stage10_field is not None
    assert stage10_field["refused"] == "harvard-references"
    assert any(item["code"] == "source-line" for item in stage10_field["misses"])

    # Case B: Writer source marker [@S2] in body, References only lists src-1.
    marker_doc = work_dir(seq) / "output" / "marker-missing-ref.docx"
    _write_cited_docx(marker_doc, entries, [entries[0]], use_markers=True)

    stage9_marker = clear_review_references(seq, marker_doc, seat="reviewer")
    assert stage9_marker["ok"] is False
    assert any(item["code"] == "source-line" for item in stage9_marker["misses"])


def test_stage9_refuses_malformed_listed_reference_and_empty_references(
    workspace: Path,
) -> None:
    """Malformed listed references and missing References sections still fail Stage 9."""
    _write_brief()
    seq = open_sequence()
    sources = [_journal_source(workspace, idx) for idx in (1, 2, 3)]
    entries = _plant_saved_sources(seq, sources)

    malformed_doc = work_dir(seq) / "output" / f"{seq}.docx"
    _write_cited_docx(
        malformed_doc,
        entries[:2],
        entries[:2],
        italic_map={"src-1": True, "src-2": False},
    )
    bad = clear_review_references(seq, malformed_doc, seat="reviewer")
    assert bad["ok"] is False
    assert bad["cleared"] is False
    codes = {item["code"] for item in bad["misses"]}
    assert "journal-italic" in codes
    assert "source-line" not in codes

    empty_refs_doc = work_dir(seq) / "output" / "no-refs.docx"
    _write_cited_docx(
        empty_refs_doc,
        [entries[0]],
        [],
        include_references_heading=False,
    )
    missing_section = clear_review_references(seq, empty_refs_doc, seat="reviewer")
    assert missing_section["ok"] is False
    assert any(item["code"] == "references-section" for item in missing_section["misses"])


# ---------------------------------------------------------------------------
# Bug 2: Roll-forward drop and replace prune child sources/research/notes
# ---------------------------------------------------------------------------


def _setup_parent_for_roll_forward(
    workspace: Path,
    module: str,
) -> tuple[str, Path, Path, dict[str, str], dict[str, str]]:
    _write_brief(module)
    parent = open_sequence(module)
    uploads = workspace / "uploads" / module
    uploads.mkdir(parents=True, exist_ok=True)
    keep_pdf = uploads / "keep-paper.pdf"
    drop_pdf = uploads / "drop-paper.pdf"
    keep_pdf.write_bytes(PDF_BYTES)
    drop_pdf.write_bytes(PDF_BYTES)

    keep_src = {
        "id": "doi:10.1000/keep-paper",
        "origin": "upload",
        "locator": f"uploads/{module}/keep-paper.pdf",
        "author": "Alice Example",
        "year": "2022",
        "title": "Keeping coastal wetlands intact",
        "doi": "10.1000/keep-paper",
        "url": "https://example.org/keep-paper.pdf",
    }
    drop_src = {
        "id": "doi:10.1000/drop-paper",
        "origin": "upload",
        "locator": f"uploads/{module}/drop-paper.pdf",
        "author": "Example, B.",
        "year": "2018",
        "title": "Dropped coastal barrier study",
        "doi": "10.1000/drop-paper",
        "url": "https://example.org/drop-paper.pdf",
    }

    state = load_state(parent)
    state["research"] = {
        "summary": {"topic": QUESTION, "sources": [keep_src, drop_src]},
        "full": {"topic": QUESTION, "sources": [keep_src, drop_src]},
    }
    save_state(parent, state)

    keep_note = _write_note(parent, "keep-paper", "Critical note.\n\nKeeping coastal wetlands.\n")
    drop_note = _write_note(parent, "drop-paper", "Critical note.\n\nDropped coastal study.\n")
    # Sibling .docx copied alongside the review markdown
    (workspace / drop_note).with_suffix(".docx").write_bytes(b"PK\x03\x04dummy")
    receive_sources(
        parent, [keep_src, drop_src], {keep_src["id"]: keep_note, drop_src["id"]: drop_note}
    )

    download_run = {
        "attempts": {},
        "seen_urls": [keep_src["url"], drop_src["url"]],
        "failures": [],
        "papers": [
            {
                "url": keep_src["url"],
                "path": keep_src["locator"],
                "doi": keep_src["doi"],
                "title": keep_src["title"],
                "bucket": "saved",
            },
            {
                "url": drop_src["url"],
                "path": drop_src["locator"],
                "doi": drop_src["doi"],
                "title": drop_src["title"],
                "bucket": "saved",
            },
        ],
        "started_at": None,
        "last_useful_at": None,
        "stopped": False,
        "stop_reason": None,
    }
    (sequence_dir(module, 1) / "download-run.json").write_text(
        json.dumps(download_run, indent=2) + "\n",
        encoding="utf-8",
    )
    return parent, keep_pdf, drop_pdf, keep_src, drop_src


def _clone_child(module: str, parent: str) -> str:
    draft = essay_sequence_new(module, "preview", parent=parent)
    assert draft["ok"] is True, draft
    saved = essay_sequence_new(
        module, "save", parent=parent, previewFingerprint=draft["previewFingerprint"]
    )
    assert saved["ok"] is True, saved
    return str(saved["version_id"])


def test_roll_forward_drop_prunes_child_sources_research_and_note_keeps_upload_pdf(
    workspace: Path,
) -> None:
    """Dropping a paper prunes child sources.json, state research, and copied note only."""
    parent, _keep_pdf, drop_pdf, keep_src, drop_src = _setup_parent_for_roll_forward(
        workspace, MODULE
    )
    parent_sources_before = (work_dir(parent) / "sources.json").read_bytes()
    parent_state_before = (work_dir(parent) / "state.json").read_bytes()

    child = _clone_child(MODULE, parent)
    dropped = essay_stage(
        child,
        "annotated-bibliography",
        paperChoice={"paper": drop_src["doi"], "choice": "drop"},
    )
    assert dropped["ok"] is True, dropped
    assert dropped["unlisted"] is True
    assert dropped["file_kept"] is True

    # Shared upload PDF stays untouched.
    assert drop_pdf.is_file()
    assert drop_pdf.read_bytes() == PDF_BYTES

    # Child sources.json drops drop_src while keeping keep_src and monotonic short_ids_issued.
    child_sources = _stored_sources_json(child)
    child_entries = child_sources["entries"]
    assert isinstance(child_entries, list)
    assert [entry["source_id"] for entry in child_entries] == [keep_src["id"]]
    assert child_entries[0]["short_id"] == "S1"
    assert child_sources["short_ids_issued"] == 2

    # Child state.json["research"] summary and full lists drop drop_src.
    child_state = load_state(child)
    assert [row["id"] for row in child_state["research"]["summary"]["sources"]] == [keep_src["id"]]
    assert [row["id"] for row in child_state["research"]["full"]["sources"]] == [keep_src["id"]]

    # Copied review note for dropped paper is cleaned up so uncovered_notes stays empty.
    child_reviews = work_dir(child) / "output" / "reviews"
    assert not (child_reviews / "drop-paper.md").exists()
    assert not (child_reviews / "drop-paper.record.json").exists()
    assert not (child_reviews / "drop-paper.docx").exists()
    assert (child_reviews / "keep-paper.md").is_file()
    assert uncovered_notes(child) == []

    # Parent sequence records are untouched.
    assert (work_dir(parent) / "sources.json").read_bytes() == parent_sources_before
    assert (work_dir(parent) / "state.json").read_bytes() == parent_state_before
    assert (work_dir(parent) / "output" / "reviews" / "drop-paper.md").is_file()


def test_roll_forward_replace_prunes_child_and_prevents_resurrection(
    workspace: Path,
) -> None:
    """Replacing a paper prunes it so a subsequent receive_sources does not resurrect it."""
    module = "MOD2004AA"
    parent, _keep_pdf, drop_pdf, keep_src, drop_src = _setup_parent_for_roll_forward(
        workspace, module
    )
    child = _clone_child(module, parent)
    replaced = essay_stage(
        child,
        "annotated-bibliography",
        paperChoice={"paper": drop_src["doi"], "choice": "replace"},
    )
    assert replaced["ok"] is True, replaced
    assert drop_pdf.read_bytes() == PDF_BYTES

    replacement = {
        "id": "doi:10.1000/new-paper",
        "origin": "upload",
        "locator": f"uploads/{module}/new-paper.pdf",
        "author": "Student Example",
        "year": "2025",
        "title": "Replacement coastal barrier study",
        "doi": "10.1000/new-paper",
    }
    (workspace / replacement["locator"]).write_bytes(PDF_BYTES)
    new_note = _write_note(child, "new-paper", "Critical note.\n\nReplacement study.\n")
    receive_sources(child, [keep_src, replacement], {replacement["id"]: new_note})

    child_sources = _stored_sources_json(child)
    child_entries = child_sources["entries"]
    assert isinstance(child_entries, list)
    assert [entry["source_id"] for entry in child_entries] == [keep_src["id"], replacement["id"]]
    # S2 belonged to the removed paper and must not be reused.
    assert [entry["short_id"] for entry in child_entries] == ["S1", "S3"]
    assert child_sources["short_ids_issued"] == 3
    assert uncovered_notes(child) == []


# ---------------------------------------------------------------------------
# Bug 3: Stop receive_sources creating bare-locator duplicates from summary
# ---------------------------------------------------------------------------


def test_receive_sources_skips_stale_bare_locator_summary_placeholders(
    workspace: Path,
) -> None:
    """Stale bare-locator summary rows must not create duplicate placeholder entries."""
    _write_brief()
    seq = open_sequence()

    full_sources = [
        {
            "id": "doi:10.1000/alpha",
            "origin": "upload",
            "locator": f"uploads/{MODULE}/alpha.pdf",
            "author": "Alice Example",
            "year": "2021",
            "title": "Alpha coastal paper",
            "doi": "10.1000/alpha",
        },
        {
            "id": "doi:10.1000/beta",
            "origin": "upload",
            "locator": f"uploads/{MODULE}/beta.pdf",
            "author": "Example, B.",
            "year": "2022",
            "title": "Beta coastal paper",
            "doi": "10.1000/beta",
        },
        {
            "id": "doi:10.1000/gamma",
            "origin": "upload",
            "locator": f"uploads/{MODULE}/gamma.pdf",
            "author": "Student Example",
            "year": "2023",
            "title": "Gamma coastal paper",
            "doi": "10.1000/gamma",
        },
    ]
    # Stale 4a summary rows: bare loc: placeholders with normalized/superseded paths.
    stale_summary = [
        {
            "id": f"loc:uploads/{MODULE.lower()}/alpha.pdf",
            "locator": f"./uploads/{MODULE}/alpha.pdf",
            "author": "",
            "year": "",
            "title": "",
            "doi": "",
        },
        {
            "id": f"loc:uploads/{MODULE.lower()}/beta.pdf",
            "locator": "",
            "author": "",
            "year": "",
            "title": "",
            "doi": "",
        },
        {
            "id": f"loc:uploads/{MODULE.lower()}/superseded-draft.pdf",
            "locator": f"uploads/{MODULE}/superseded-draft.pdf",
            "author": "",
            "year": "",
            "title": "",
            "doi": "",
        },
    ]

    state = load_state(seq)
    state["research"] = {
        "summary": {"topic": QUESTION, "sources": stale_summary},
        "full": {"topic": QUESTION, "sources": full_sources},
    }
    save_state(seq, state)

    # all_gathered must prefer full over stale summary and drop bare placeholders.
    gathered = all_gathered(seq)
    assert [row["id"] for row in gathered] == [row["id"] for row in full_sources]

    notes = {row["id"]: _write_note(seq, f"note-{idx}") for idx, row in enumerate(full_sources, 1)}
    receive_sources(seq, full_sources, notes)

    stored = _stored_sources_json(seq)
    entries = stored["entries"]
    assert isinstance(entries, list)
    assert len(entries) == 3
    assert [entry["short_id"] for entry in entries] == ["S1", "S2", "S3"]
    assert [entry["source_id"] for entry in entries] == [row["id"] for row in full_sources]
    assert all(not entry["source_id"].startswith("loc:") for entry in entries)

    # Also verify when full is not yet in state.json["research"] and only summary has bare rows.
    seq2 = open_sequence()
    state2 = load_state(seq2)
    state2["research"] = {
        "summary": {"topic": QUESTION, "sources": stale_summary},
        "full": None,
    }
    save_state(seq2, state2)
    notes2 = {row["id"]: _write_note(seq2, f"n-{idx}") for idx, row in enumerate(full_sources, 1)}
    receive_sources(seq2, full_sources, notes2)
    entries2 = _stored_sources_json(seq2)["entries"]
    assert isinstance(entries2, list)
    assert len(entries2) == 3
    assert [entry["short_id"] for entry in entries2] == ["S1", "S2", "S3"]


# ---------------------------------------------------------------------------
# Bug 4: Enrich empty bibliographic fields on existing frozen entries
# ---------------------------------------------------------------------------


def test_receive_sources_enriches_empty_biblio_fields_and_rebuilds_reference(
    workspace: Path,
) -> None:
    """Empty print/biblio fields on a frozen entry are filled from a later verified supply."""
    _write_brief()
    seq = open_sequence()
    write_upload(workspace, MODULE, "canopy.md", "Alice Example\n2023\nUrban canopy equity\n")
    note = _write_note(seq, "canopy-note", "Critical note.\n\nUrban canopy equity.\n")

    initial = {
        "id": "canopy-1",
        "origin": "upload",
        "locator": f"uploads/{MODULE}/canopy.md",
        "author": "Alice Example",
        "year": "2023",
        "title": "Urban canopy equity",
        "doi": "",
    }
    receive_sources(seq, [initial], {"canopy-1": note})
    first = load_citation_list(seq)["entries"][0]
    assert first["usable"] is True
    assert first["container"] == ""
    assert first["volume"] == ""
    assert first["pages"] == ""
    assert first["doi"] == ""

    enriched_supply = {
        "id": "canopy-1",
        "origin": "upload",
        "locator": f"uploads/{MODULE}/canopy.md",
        "author": "Alice Example",
        "year": "2023",
        "title": "Urban canopy equity",
        "doi": "10.1000/canopy",
        "container": "Urban Forestry Journal",
        "volume": "14",
        "issue": "2",
        "pages": "45-62",
        "field_sources": {
            "doi": "lookup",
            "container": "lookup",
            "volume": "lookup",
            "issue": "lookup",
            "pages": "lookup",
        },
    }
    receive_sources(seq, [enriched_supply], {"canopy-1": note})

    stored = _stored_sources_json(seq)
    entries = stored["entries"]
    assert isinstance(entries, list)
    assert len(entries) == 1
    entry = entries[0]
    assert entry["short_id"] == "S1"
    assert entry["doi"] == "10.1000/canopy"
    assert entry["container"] == "Urban Forestry Journal"
    assert entry["volume"] == "14"
    assert entry["issue"] == "2"
    assert entry["pages"] == "45-62"
    assert "Urban Forestry Journal" in entry["reference"]
    assert "14(2)" in entry["reference"]
    assert "pp. 45-62" in entry["reference"]
    assert "doi:10.1000/canopy" in entry["reference"]

    presented = load_citation_list(seq)["entries"][0]
    assert presented["usable"] is True, presented
    assert presented["conflict"] == ""
    assert presented["gap"] == ""


def test_receive_sources_preserves_populated_fields_and_rejects_unverified_model_fields(
    workspace: Path,
) -> None:
    """Populated frozen fields stay immutable and unverified model fields are ignored."""
    _write_brief()
    seq = open_sequence()
    write_upload(workspace, MODULE, "coastal.md", "Coastal flood limits\n2024\n")
    note = _write_note(seq, "coastal-note", "Critical note.\n\nCoastal flood limits.\n")

    initial = {
        "id": "coastal-1",
        "origin": "upload",
        "locator": f"uploads/{MODULE}/coastal.md",
        "author": "",
        "year": "2024",
        "title": "Coastal flood limits",
        "doi": "",
    }
    receive_sources(seq, [initial], {"coastal-1": note})
    before = _stored_sources_json(seq)["entries"][0]
    assert before["author"] == ""
    assert before["in_text"] == ""

    later = {
        "id": "coastal-1",
        "origin": "upload",
        "locator": f"uploads/{MODULE}/coastal.md",
        "author": "Example, B.",
        "year": "1999",  # Conflicts with already-populated 2024 -> must NOT overwrite.
        "title": "Conflicting title",  # Conflicts with already-populated title -> must NOT overwrite.
        "doi": "10.1000/coastal",
        "container": "Coastal Review",
        "pages": "99-100",  # Marked as unverified model provenance -> must NOT be copied.
        "field_sources": {
            "author": "lookup",
            "doi": "lookup",
            "container": "lookup",
            "pages": "model",
        },
    }
    receive_sources(seq, [later], {"coastal-1": note})

    after = _stored_sources_json(seq)["entries"][0]
    assert after["short_id"] == "S1"
    assert after["author"] == "Example, B."
    assert after["authors"] == [{"family": "Example", "given": "B."}]
    assert after["year"] == "2024"
    assert after["title"] == "Coastal flood limits"
    assert after["doi"] == "10.1000/coastal"
    assert after["container"] == "Coastal Review"
    assert after["pages"] == ""
    assert after["in_text"] == "(Example, 2024)"
    assert "Coastal Review" in after["reference"]
    assert "2024" in after["reference"]
    assert "1999" not in after["reference"]
    assert "99-100" not in after["reference"]

    presented = load_citation_list(seq)["entries"][0]
    assert presented["usable"] is True, presented
    assert presented["conflict"] == ""


def test_parse_citation_ids_handles_escaped_quotes_and_unclosed_backslashes_linearly() -> None:
    """_parse_citation_ids unescapes quoted tokens and avoids ReDoS on unclosed escapes."""
    instr = r'CITATION "doi:10.1000/\"quoted\"\\id" \p 12 \m "src-2" \l 1033'
    assert _parse_citation_ids(instr) == [r'doi:10.1000/"quoted"\id', "src-2"]

    unclosed_bare = '"' + r"\!" * 40
    unclosed_citation = "CITATION " + unclosed_bare
    started = time.perf_counter()
    assert _parse_citation_ids(unclosed_bare) == []
    assert _parse_citation_ids(unclosed_citation) == [unclosed_bare]
    assert time.perf_counter() - started < 0.5
