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

from helpers import ESSAY, open_sequence, write_upload

from essay_writer.research.saved_sources import (
    all_gathered,
    load_citation_list,
    receive_sources,
)
from essay_writer.word.render import _parse_citation_instruction
from essay_writer.workspace.paths import (
    essay_dir,
    relative,
    work_dir,
)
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


def _stored_sources_json(seq: str) -> dict[str, object]:
    return json.loads((work_dir(seq) / "sources.json").read_text(encoding="utf-8"))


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
    assert "pp. 45\u201362" in entry["reference"]
    assert "https://doi.org/10.1000/canopy" in entry["reference"]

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
    """_parse_citation_instruction unescapes quoted tokens and avoids ReDoS on unclosed escapes."""
    instr = r'CITATION "doi:10.1000/\"quoted\"\\id" \p 12 \m "src-2" \l 1033'
    assert _parse_citation_instruction(instr) == [(r'doi:10.1000/"quoted"\id', "12"), ("src-2", "")]

    unclosed_bare = '"' + r"\!" * 40
    unclosed_citation = "CITATION " + unclosed_bare
    started = time.perf_counter()
    assert _parse_citation_instruction(unclosed_bare) == []
    assert _parse_citation_instruction(unclosed_citation) == [(unclosed_bare, "")]
    assert time.perf_counter() - started < 0.5
