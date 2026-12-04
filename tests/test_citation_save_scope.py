"""The stage 4b save over every caller that reaches it.

The shipped save callers are ``receive_sources``, ``_store_list_official``, and
``attach_note``. Each of them already carries a stored short id and a stored
author list into the save, so the save only stores what it is given: an id is
kept when one arrives, and a new entry takes the next id. Authors are written
from the entry's own look-up fields, and a non-empty saved list is kept.

These tests drive that whole scope from the outside, through
``receive_sources`` and the record on disk, so a later change to the save is
checked against what a student's run actually stores.
"""

from __future__ import annotations

import json
from pathlib import Path

from helpers import open_sequence

from essay_writer.citation_list import attach_note, receive_sources
from essay_writer.paths import relative, work_dir, workspace_root
from essay_writer.sources import stored_authors


def _canonical(record: dict) -> str:
    return json.dumps(record, indent=2, ensure_ascii=False) + "\n"


def _path(seq: str) -> Path:
    return work_dir(seq) / "citation-list.json"


def _stored(seq: str) -> dict:
    return json.loads(_path(seq).read_text(encoding="utf-8"))


def _write(seq: str, record: dict) -> None:
    _path(seq).write_text(_canonical(record), encoding="utf-8")


def _note(seq: str, name: str, prose: str) -> str:
    folder = work_dir(seq) / "output" / "reviews"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.md"
    path.write_text(prose, encoding="utf-8")
    return relative(path)


def _source(ident: str, **fields: object) -> dict:
    row: dict = {"id": ident, "locator": f"uploads/MOD1004AA/{ident}.md"}
    row.update(fields)
    return row


def _entry(seq: str, ident: str) -> dict:
    found = [item for item in _stored(seq)["entries"] if item.get("source_id") == ident]
    assert len(found) == 1, _stored(seq)
    return found[0]


def test_a_second_supply_keeps_the_stored_id_and_the_stored_authors(workspace) -> None:
    """An id and an author list already on the entry survive a supply that brings neither."""
    seq = open_sequence()
    first = _source(
        "kept-1",
        author="Ada Lovelace",
        year="2020",
        title="A paper that keeps its stored fields",
    )
    receive_sources(seq, [first], {})
    saved = _entry(seq, "kept-1")
    assert saved["short_id"] == "S1"
    assert saved["authors"] == [{"family": "Lovelace", "given": "Ada"}]

    bare = _source("kept-1", year="2020", title="A paper that keeps its stored fields")
    again = receive_sources(seq, [bare], {})
    entry = _entry(seq, "kept-1")
    assert entry["short_id"] == "S1"
    assert entry["authors"] == [{"family": "Lovelace", "given": "Ada"}]
    assert _stored(seq)["short_ids_issued"] == 1
    assert "already" in " ".join(again["already"]).casefold()
    assert workspace is not None


def test_a_matched_source_under_a_new_id_keeps_the_stored_id(workspace) -> None:
    """A source matched by its DOI under another id keeps the id already on the list."""
    seq = open_sequence()
    first = _source(
        "doi-1",
        author="Grace Hopper",
        year="2019",
        title="A matched paper",
        doi="10.1000/matched",
    )
    receive_sources(seq, [first], {})
    assert _entry(seq, "doi-1")["short_id"] == "S1"

    renamed = _source(
        "doi-1-copy",
        author="Grace Hopper",
        year="2019",
        title="A matched paper",
        doi="10.1000/matched",
    )
    receive_sources(seq, [renamed], {})
    entries = _stored(seq)["entries"]
    assert len(entries) == 1
    assert entries[0]["source_id"] == "doi-1"
    assert entries[0]["short_id"] == "S1"
    assert entries[0]["authors"] == [{"family": "Hopper", "given": "Grace"}]
    assert workspace is not None


def test_a_new_source_after_a_stored_list_takes_the_next_id(workspace) -> None:
    """A new entry gets one id past every id already issued, and no gap is filled."""
    seq = open_sequence()
    rows = [
        _source("new-1", author="Ada Lovelace", year="2020", title="First work"),
        _source("new-2", author="Grace Hopper", year="2021", title="Second work"),
        _source("new-3", author="Mary Jackson", year="2022", title="Third work"),
    ]
    receive_sources(seq, rows, {})
    listed = _stored(seq)
    assert [entry["short_id"] for entry in listed["entries"]] == ["S1", "S2", "S3"]
    assert listed["short_ids_issued"] == 3

    listed["entries"] = [listed["entries"][0], listed["entries"][2]]
    _write(seq, listed)
    fresh = _source("new-4", author="Katherine Johnson", year="2023", title="Fourth work")
    receive_sources(seq, [rows[1], fresh], {})
    again = _stored(seq)
    by_id = {entry["source_id"]: entry["short_id"] for entry in again["entries"]}
    assert by_id["new-1"] == "S1"
    assert by_id["new-3"] == "S3"
    assert by_id["new-2"] == "S4"
    assert by_id["new-4"] == "S5"
    assert "S2" not in by_id.values()
    assert again["short_ids_issued"] == 5
    assert workspace is not None


def test_a_stored_count_that_is_not_a_whole_number_reads_as_none_issued(workspace) -> None:
    """A stored issue count that is not a whole number is not a count, so ids start at S1."""
    for stored_count in (True, False, -3, "4", 2.5, None, [], {"issued": 3}):
        seq = open_sequence()
        listed = _stored(seq) if _path(seq).is_file() else {"written": False, "entries": []}
        listed["short_ids_issued"] = stored_count
        _write(seq, listed)
        source = _source(f"count-{seq}", author="Ada Lovelace", year="2020", title="A work")
        receive_sources(seq, [source], {})
        entry = _entry(seq, f"count-{seq}")
        assert entry["short_id"] == "S1", stored_count
        assert _stored(seq)["short_ids_issued"] == 1, stored_count
    assert workspace is not None


def test_a_record_without_the_saved_fields_gains_them_once(workspace) -> None:
    """A record saved before these fields existed gains the id and the authors on the next save."""
    seq = open_sequence()
    old = {
        "written": True,
        "entries": [
            {
                "source_id": "old-1",
                "locator": "uploads/MOD1004AA/old-1.md",
                "author": "Ada Lovelace",
                "year": "2020",
                "title": "A work saved before short ids",
                "doi": "",
                "in_text": "(Lovelace, 2020)",
                "reference": "Lovelace, A. (2020) 'A work saved before short ids'.",
                "note": "",
            },
            {
                "source_id": "old-2",
                "locator": "uploads/MOD1004AA/old-2.md",
                "author": "",
                "year": "2021",
                "title": "A work saved with no author",
                "doi": "",
                "in_text": "",
                "reference": "",
                "note": "",
            },
        ],
    }
    _write(seq, old)
    sources = [
        _source("old-1", author="Ada Lovelace", year="2020", title="A work saved before short ids"),
        _source("old-2", year="2021", title="A work saved with no author"),
    ]
    receive_sources(seq, sources, {})
    saved = _stored(seq)
    assert [entry["short_id"] for entry in saved["entries"]] == ["S1", "S2"]
    assert saved["short_ids_issued"] == 2
    assert saved["entries"][0]["authors"] == [{"family": "Lovelace", "given": "Ada"}]
    assert saved["entries"][1]["authors"] == []

    snapshot = _path(seq).read_text(encoding="utf-8")
    receive_sources(seq, list(reversed(sources)), {})
    assert _path(seq).read_text(encoding="utf-8") == snapshot
    assert workspace is not None


def test_a_note_attach_keeps_the_stored_id_and_authors(workspace) -> None:
    """The note attach reaches the same save: the id and the author list are unchanged."""
    seq = open_sequence()
    source = _source(
        "attach-1",
        author="Mary Jackson",
        year="2022",
        title="A paper whose note arrives later",
    )
    note = _note(seq, "attach-note", "The gathered note.\n")
    receive_sources(seq, [source], {"attach-1": note})
    before = _entry(seq, "attach-1")
    assert before["short_id"] == "S1"
    assert before["authors"] == [{"family": "Jackson", "given": "Mary"}]

    (workspace_root() / before["note"]).write_text("A note replaced.\n", encoding="utf-8")
    attached = attach_note(seq, "attach-1", "The note written after the list.\n")
    assert attached["wrote"] is True
    after = _entry(seq, "attach-1")
    assert after["short_id"] == before["short_id"]
    assert after["authors"] == before["authors"]
    assert after["in_text"] == before["in_text"]
    assert after["reference"] == before["reference"]
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_frozen_entry_reaches_the_save_with_its_own_fields(workspace) -> None:
    """A listed source supplied again stores what the frozen entry and its source hold."""
    seq = open_sequence()
    source = _source(
        "frozen-1",
        author="Ada Lovelace",
        year="2020",
        title="A paper that keeps its first wording",
        doi="10.1000/frozen",
    )
    note = _note(seq, "frozen-note", "The gathered note.\n")
    receive_sources(seq, [source], {"frozen-1": note})
    first = _entry(seq, "frozen-1")

    again = dict(source, title="A different title supplied later")
    receive_sources(seq, [again], {"frozen-1": note})
    second = _entry(seq, "frozen-1")
    assert second["short_id"] == first["short_id"]
    assert second["title"] == first["title"]
    assert second["in_text"] == first["in_text"]
    assert second["reference"] == first["reference"]
    assert second["authors"] == stored_authors(second, again)
    assert second["authors"] == first["authors"]
    assert workspace is not None
