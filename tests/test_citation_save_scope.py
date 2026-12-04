"""The stage 4b save over every caller that reaches it.

The shipped save callers are ``receive_sources``, ``_store_list_official``, and
``attach_note``. Each of them already carries a stored short id and a stored
author list into the save, so the save only stores what it is given: an id is
kept when one arrives, and a new entry takes the next id. Authors are written
from the entry's own look-up fields, and a non-empty saved list is kept.

The official refresh is the caller reached when a student opens a newer file
for a paper already on the list. It is driven here through
``load_citation_list``, which is the shipped reader the later steps use. That
refresh rewrites the opened source, the research note, and the list entry, and
the entry then reaches the same save. The stored short id and the stored
authors are carried into it.

These tests drive that whole scope from the outside, through
``receive_sources``, ``load_citation_list``, and the record on disk, so a later
change to the save is checked against what a student's run actually stores.

An empty author list is filled on the refresh save when the opened source
later carries an author, the same fill ``receive_sources`` already does. That
fill is checked for a first newer file, a second one, a source that gains an
author but no newer file, one entry beside another, a source with no year, a
source under a new id, a blank author, a different author, and a missing note.
The same fill is checked when that opened source brings structured names or an
authors list and no display author string. A list of names, structured people,
an organisation, a family name, and a name carried only inside blank fields all
fill. Structured names replace a stored list. A list of name strings does not.
Nothing is written when the file is unchanged or the note is missing. A blank
authors list stays empty.
"""

from __future__ import annotations

import json
from pathlib import Path

from helpers import open_sequence

from essay_writer.canon import file_sha256
from essay_writer.citation_list import attach_note, load_citation_list, receive_sources
from essay_writer.paths import relative, work_dir, workspace_root
from essay_writer.sources import stored_authors
from essay_writer.state import load_state, save_state

MODULE = "MOD1004AA"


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


def _opened_file(seq: str, name: str, text: str) -> str:
    """Write the uploaded file an entry points at, and return its locator."""
    folder = workspace_root() / "uploads" / MODULE
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")
    return f"uploads/{MODULE}/{name}"


def _gathered(seq: str, rows: list[dict]) -> None:
    """Store the gathered sources the reader links an entry to."""
    state = load_state(seq)
    state["research"] = {"summary": {"sources": rows}, "full": None}
    save_state(seq, state)


def _gathered_rows(seq: str) -> list[dict]:
    """The gathered sources already on the research record."""
    return list(load_state(seq)["research"]["summary"]["sources"])


def _presented(seq: str, ident: str) -> dict:
    shown = [item for item in load_citation_list(seq)["entries"] if item.get("source_id") == ident]
    assert len(shown) == 1, load_citation_list(seq)
    return shown[0]


def _record(seq: str, ident: str) -> dict:
    path = work_dir(seq) / "output" / "source-records" / f"{ident}.record.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _note_record(seq: str, name: str) -> dict:
    path = work_dir(seq) / "output" / "reviews" / f"{name}.record.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _refresh_ready(seq: str) -> dict:
    """One listed paper, its opened file, its note, and the stored copies the refresh reads.

    The first read is what writes the opened source's own record, so a later
    file has a digest to differ from. The paper's author arrives on the source
    that is saved, not from any look-up card.
    """
    locator = _opened_file(seq, "keith.md", "The first file for this paper.\n")
    source = _source(
        "keith",
        locator=locator,
        author="Keith, A. and Jones, B.",
        year="2026",
        title="Counting fish after the closure",
        doi="10.1371/journal.pone.0340369",
    )
    note = _note(seq, "keith-note", "The gathered note.\n")
    receive_sources(seq, [source], {"keith": note})
    _gathered(seq, [source])
    load_citation_list(seq)
    saved = _entry(seq, "keith")
    assert saved["short_id"] == "S1"
    assert saved["authors"] == [
        {"family": "Keith", "given": "A."},
        {"family": "Jones", "given": "B."},
    ]
    assert _record(seq, "keith")["file_sha256"]
    return saved


def _authorless_ready(seq: str, ident: str = "plain") -> dict:
    """One listed paper with no author at all, opened, noted, and stored.

    The source that is saved carries no author, so the list stores an empty
    author list and an empty short form. A later file and a later author are
    added by each caller.
    """
    locator = _opened_file(seq, f"{ident}.md", "The first file for a paper with no named author.\n")
    source = _source(
        ident,
        locator=locator,
        year="2019",
        title="A paper with no named author",
    )
    receive_sources(seq, [source], {ident: _note(seq, f"{ident}-note", "The gathered note.\n")})
    _gathered(seq, [source])
    load_citation_list(seq)
    saved = _entry(seq, ident)
    assert saved["short_id"] == "S1"
    assert saved["author"] == ""
    assert saved["authors"] == []
    assert saved["in_text"] == ""
    assert _record(seq, ident)["file_sha256"]
    return saved


def _gathered_gains(seq: str, ident: str, **fields: object) -> None:
    """Give the gathered source the look-up fields a later gather carries."""
    state = load_state(seq)
    for row in state["research"]["summary"]["sources"]:
        if isinstance(row, dict) and row.get("id") == ident:
            row.update(fields)
    save_state(seq, state)


def test_a_newer_opened_file_keeps_the_stored_id_and_authors(workspace) -> None:
    """The official refresh reaches the save with the entry already on disk."""
    seq = open_sequence()
    first = _refresh_ready(seq)
    digest = _record(seq, "keith")["file_sha256"]

    _opened_file(seq, "keith.md", "A newer file for the same paper.\n")
    shown = _presented(seq, "keith")
    assert shown["in_text"] == "(Keith and Jones, 2026)"
    reread = _record(seq, "keith")["file_sha256"]
    assert reread and reread != digest

    after = _entry(seq, "keith")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["authors"] == first["authors"]
    assert after["authors"] == [
        {"family": "Keith", "given": "A."},
        {"family": "Jones", "given": "B."},
    ]
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_newer_file_that_moves_the_year_keeps_the_stored_id_and_authors(workspace) -> None:
    """The refresh rewrites the stored year and short form, and the id and authors stay."""
    seq = open_sequence()
    first = _refresh_ready(seq)
    state = load_state(seq)
    state["research"]["summary"]["sources"][0]["year"] = "2028"
    save_state(seq, state)
    _opened_file(seq, "keith.md", "A newer file that moves the year forward.\n")

    shown = _presented(seq, "keith")
    assert shown["year"] == "2028"
    assert shown["in_text"] == "(Keith and Jones, 2028)"

    after = _entry(seq, "keith")
    assert after["short_id"] == first["short_id"]
    assert after["authors"] == first["authors"]
    assert after["year"] == "2028"
    assert after["in_text"] == "(Keith and Jones, 2028)"
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_newer_file_keeps_a_later_entry_id_and_the_other_entries_intact(workspace) -> None:
    """A refresh of one entry leaves the neighbouring ids and author lists alone."""
    seq = open_sequence()
    first = _refresh_ready(seq)
    second = _source(
        "later",
        locator=_opened_file(seq, "later.md", "The first file for the second paper.\n"),
        author="Mary Jackson",
        year="2022",
        title="A second paper on the same corridor",
    )
    receive_sources(seq, [second], {"later": _note(seq, "later-note", "The second note.\n")})
    _gathered(seq, [*_gathered_rows(seq), second])
    load_citation_list(seq)
    before = {item["source_id"]: item for item in _stored(seq)["entries"]}
    assert [before[ident]["short_id"] for ident in ("keith", "later")] == ["S1", "S2"]
    assert before["later"]["authors"] == [{"family": "Jackson", "given": "Mary"}]
    keith_digest = _record(seq, "keith")["file_sha256"]
    later_digest = _record(seq, "later")["file_sha256"]

    newer = "A newer file for the second paper.\n"
    locator = _opened_file(seq, "later.md", newer)
    _presented(seq, "later")

    refreshed = _record(seq, "later")["file_sha256"]
    assert refreshed == file_sha256(workspace_root() / locator)
    assert refreshed != later_digest
    assert _record(seq, "keith")["file_sha256"] == keith_digest

    after = {item["source_id"]: item for item in _stored(seq)["entries"]}
    assert after["keith"]["short_id"] == first["short_id"] == "S1"
    assert after["keith"]["authors"] == first["authors"]
    assert after["later"]["short_id"] == "S2"
    assert after["later"]["authors"] == [{"family": "Jackson", "given": "Mary"}]
    assert _stored(seq)["short_ids_issued"] == 2
    assert workspace is not None


def test_a_newer_file_under_a_new_source_id_keeps_the_stored_id_and_authors(workspace) -> None:
    """A refresh that links by locator takes the newer source id and keeps the id and authors."""
    seq = open_sequence()
    first = _refresh_ready(seq)
    state = load_state(seq)
    state["research"]["summary"]["sources"][0]["id"] = "keith-renamed"
    save_state(seq, state)
    _opened_file(seq, "keith.md", "A newer file under a renamed gathered source.\n")

    shown = _presented(seq, "keith-renamed")
    assert shown["in_text"] == "(Keith and Jones, 2026)"

    stored = _stored(seq)
    assert [item["source_id"] for item in stored["entries"]] == ["keith-renamed"]
    after = _entry(seq, "keith-renamed")
    assert after["short_id"] == first["short_id"]
    assert after["short_id"] == "S1"
    assert after["authors"] == first["authors"]
    assert stored["short_ids_issued"] == 1
    assert workspace is not None


def test_a_newer_file_for_a_paper_with_no_author_keeps_the_empty_author_list(workspace) -> None:
    """A refresh copies the look-up fields it is handed. A paper with no author stays empty."""
    seq = open_sequence()
    locator = _opened_file(seq, "plain.md", "The first file for a paper with no named author.\n")
    source = _source("plain", locator=locator, year="2019", title="A paper with no named author")
    receive_sources(seq, [source], {"plain": _note(seq, "plain-note", "The gathered note.\n")})
    _gathered(seq, [source])
    load_citation_list(seq)
    before = _entry(seq, "plain")
    assert before["short_id"] == "S1"
    assert before["authors"] == []
    digest = _record(seq, "plain")["file_sha256"]

    _opened_file(seq, "plain.md", "A newer file, still with no named author.\n")
    _presented(seq, "plain")
    assert _record(seq, "plain")["file_sha256"] != digest

    after = _entry(seq, "plain")
    assert after["short_id"] == "S1"
    assert after["authors"] == []
    assert after["author"] == ""
    assert after["in_text"] == ""
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_second_newer_file_keeps_the_same_id_and_authors(workspace) -> None:
    """Each newer file refreshes once. The id and authors are the same after the second."""
    seq = open_sequence()
    first = _refresh_ready(seq)
    first_digest = _record(seq, "keith")["file_sha256"]
    second_text = "The second file for this paper.\n"
    second_locator = _opened_file(seq, "keith.md", second_text)
    _presented(seq, "keith")
    second_digest = _record(seq, "keith")["file_sha256"]
    assert second_digest == file_sha256(workspace_root() / second_locator)
    assert second_digest != first_digest
    second = _entry(seq, "keith")

    third_text = "The third file for this paper.\n"
    third_locator = _opened_file(seq, "keith.md", third_text)
    _presented(seq, "keith")
    third_digest = _record(seq, "keith")["file_sha256"]
    assert third_digest == file_sha256(workspace_root() / third_locator)
    assert third_digest not in {first_digest, second_digest}
    third = _entry(seq, "keith")

    assert second["short_id"] == first["short_id"]
    assert third["short_id"] == first["short_id"]
    assert second["authors"] == first["authors"]
    assert third["authors"] == first["authors"]
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_look_up_card_does_not_hand_authors_to_the_refresh(workspace) -> None:
    """A refresh saves only the fields the opened source carries. A look-up card is not read."""
    seq = open_sequence()
    locator = _opened_file(seq, "carded.md", "The first file for a paper with no named author.\n")
    source = _source("carded", locator=locator, year="2019", title="A paper with no named author")
    receive_sources(seq, [source], {"carded": _note(seq, "carded-note", "The gathered note.\n")})
    _gathered(seq, [source])
    load_citation_list(seq)
    assert _entry(seq, "carded")["authors"] == []
    digest = _record(seq, "carded")["file_sha256"]

    card = {
        "openalex": {
            "hits": [
                {
                    "title": "A paper with no named author",
                    "year": "2019",
                    "doi": "10.1000/carded",
                    "authors": ["Grace Hopper", "Ada Lovelace"],
                }
            ]
        }
    }
    (work_dir(seq) / "dig-card.json").write_text(json.dumps(card), encoding="utf-8")

    _opened_file(seq, "carded.md", "A newer file for a paper whose source has no author.\n")
    _presented(seq, "carded")
    assert _record(seq, "carded")["file_sha256"] != digest

    after = _entry(seq, "carded")
    assert after["short_id"] == "S1"
    assert after["authors"] == []
    assert after["author"] == ""
    assert _record(seq, "carded")["author"] == ""
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_newer_file_whose_source_has_no_author_keeps_the_stored_author_list(workspace) -> None:
    """A refresh takes the fields the opened source carries. A stored author list is not emptied."""
    seq = open_sequence()
    first = _refresh_ready(seq)
    state = load_state(seq)
    state["research"]["summary"]["sources"][0].pop("author")
    save_state(seq, state)
    digest = _record(seq, "keith")["file_sha256"]
    locator = _opened_file(seq, "keith.md", "A newer file whose gathered source has no author.\n")

    _presented(seq, "keith")

    refreshed = _record(seq, "keith")["file_sha256"]
    assert refreshed == file_sha256(workspace_root() / locator)
    assert refreshed != digest
    assert _record(seq, "keith")["author"] == ""

    after = _entry(seq, "keith")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["authors"] == first["authors"]
    assert after["authors"] == [
        {"family": "Keith", "given": "A."},
        {"family": "Jones", "given": "B."},
    ]
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_newer_file_fills_an_empty_author_list_from_the_opened_source(workspace) -> None:
    """A paper listed with no author fills its empty list when its opened source later has one."""
    seq = open_sequence()
    first = _authorless_ready(seq)
    digest = _record(seq, "plain")["file_sha256"]

    _gathered_gains(seq, "plain", author="Bengtsson, M.")
    locator = _opened_file(seq, "plain.md", "A newer file for a paper whose author is now known.\n")
    shown = _presented(seq, "plain")

    refreshed = _record(seq, "plain")["file_sha256"]
    assert refreshed == file_sha256(workspace_root() / locator)
    assert refreshed != digest
    assert _record(seq, "plain")["author"] == "Bengtsson, M."
    assert _note_record(seq, "plain-note")["author"] == "Bengtsson, M."

    after = _entry(seq, "plain")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["author"] == "Bengtsson, M."
    assert after["authors"] == [{"family": "Bengtsson", "given": "M."}]
    assert after["in_text"] == "(Bengtsson, 2019)"
    assert after["reference"].startswith("Bengtsson, M. (2019)")
    assert _stored(seq)["short_ids_issued"] == 1
    assert shown["usable"] is True
    assert shown["conflict"] == ""
    assert workspace is not None


def test_a_second_newer_file_keeps_the_author_list_a_refresh_filled(workspace) -> None:
    """A filled author list is stored, so the next newer file keeps the list it finds."""
    seq = open_sequence()
    first = _authorless_ready(seq)
    _gathered_gains(seq, "plain", author="Bengtsson, M.")
    _opened_file(seq, "plain.md", "The file that first carried an author.\n")
    _presented(seq, "plain")
    filled = _entry(seq, "plain")
    assert filled["authors"] == [{"family": "Bengtsson", "given": "M."}]
    filled_digest = _record(seq, "plain")["file_sha256"]

    locator = _opened_file(
        seq, "plain.md", "One more file, and the author is still on the source.\n"
    )
    _presented(seq, "plain")

    again = _record(seq, "plain")["file_sha256"]
    assert again == file_sha256(workspace_root() / locator)
    assert again != filled_digest

    after = _entry(seq, "plain")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["author"] == filled["author"] == "Bengtsson, M."
    assert after["authors"] == filled["authors"]
    assert after["in_text"] == filled["in_text"] == "(Bengtsson, 2019)"
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_an_author_on_the_source_without_a_newer_file_leaves_the_empty_list_alone(
    workspace,
) -> None:
    """The fill rides on the refresh write. A source that gains an author but no newer file writes nothing."""
    seq = open_sequence()
    _authorless_ready(seq)
    digest = _record(seq, "plain")["file_sha256"]
    before = _path(seq).read_text(encoding="utf-8")

    _gathered_gains(seq, "plain", author="Bengtsson, M.")
    shown = _presented(seq, "plain")

    assert _record(seq, "plain")["file_sha256"] == digest
    assert _record(seq, "plain")["author"] == ""
    assert _path(seq).read_text(encoding="utf-8") == before

    after = _entry(seq, "plain")
    assert after["short_id"] == "S1"
    assert after["author"] == ""
    assert after["authors"] == []
    assert after["in_text"] == ""
    assert shown["usable"] is True
    assert workspace is not None


def test_a_newer_file_fills_only_the_entry_whose_source_carries_an_author(workspace) -> None:
    """Two papers listed with no author: the newer file fills the one whose source has an author."""
    seq = open_sequence()
    first = _authorless_ready(seq)
    second = _source(
        "other",
        locator=_opened_file(seq, "other.md", "The first file for a second authorless paper.\n"),
        year="2021",
        title="A second paper with no named author",
    )
    receive_sources(seq, [second], {"other": _note(seq, "other-note", "The second note.\n")})
    _gathered(seq, [*_gathered_rows(seq), second])
    load_citation_list(seq)
    assert [item["short_id"] for item in _stored(seq)["entries"]] == ["S1", "S2"]
    assert [item["authors"] for item in _stored(seq)["entries"]] == [[], []]
    other_digest = _record(seq, "other")["file_sha256"]

    _gathered_gains(seq, "plain", author="Bengtsson, M.")
    plain_locator = _opened_file(seq, "plain.md", "A newer file with an author now.\n")
    other_locator = _opened_file(seq, "other.md", "A newer file that still has no author.\n")
    _presented(seq, "plain")
    _presented(seq, "other")

    assert _record(seq, "plain")["file_sha256"] == file_sha256(workspace_root() / plain_locator)
    assert _record(seq, "other")["file_sha256"] == file_sha256(workspace_root() / other_locator)
    assert _record(seq, "other")["file_sha256"] != other_digest
    assert _record(seq, "other")["author"] == ""

    after = {item["source_id"]: item for item in _stored(seq)["entries"]}
    assert after["plain"]["short_id"] == first["short_id"] == "S1"
    assert after["plain"]["authors"] == [{"family": "Bengtsson", "given": "M."}]
    assert after["other"]["short_id"] == "S2"
    assert after["other"]["authors"] == []
    assert after["other"]["author"] == ""
    assert _stored(seq)["short_ids_issued"] == 2
    assert workspace is not None


def test_a_newer_file_fills_the_author_list_when_the_source_has_no_year(workspace) -> None:
    """The author list fills from the author alone. A missing year leaves the short form empty."""
    seq = open_sequence()
    first = _authorless_ready(seq)
    state = load_state(seq)
    state["research"]["summary"]["sources"][0].pop("year")
    save_state(seq, state)
    _gathered_gains(seq, "plain", author="Bengtsson, M.")
    locator = _opened_file(seq, "plain.md", "A newer file with an author and no year.\n")

    _presented(seq, "plain")

    assert _record(seq, "plain")["file_sha256"] == file_sha256(workspace_root() / locator)

    after = _entry(seq, "plain")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["authors"] == [{"family": "Bengtsson", "given": "M."}]
    assert after["author"] == "Bengtsson, M."
    assert after["year"] == ""
    assert after["in_text"] == ""
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_newer_file_under_a_new_source_id_fills_the_empty_author_list(workspace) -> None:
    """A refresh linked by locator takes the newer source id and fills the empty author list."""
    seq = open_sequence()
    first = _authorless_ready(seq)
    state = load_state(seq)
    state["research"]["summary"]["sources"][0]["id"] = "plain-renamed"
    save_state(seq, state)
    _gathered_gains(seq, "plain-renamed", author="Bengtsson, M.")
    locator = _opened_file(seq, "plain.md", "A newer file under a renamed gathered source.\n")

    shown = _presented(seq, "plain-renamed")

    assert _record(seq, "plain-renamed")["file_sha256"] == file_sha256(workspace_root() / locator)
    assert [item["source_id"] for item in _stored(seq)["entries"]] == ["plain-renamed"]

    after = _entry(seq, "plain-renamed")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["authors"] == [{"family": "Bengtsson", "given": "M."}]
    assert after["author"] == "Bengtsson, M."
    assert after["in_text"] == "(Bengtsson, 2019)"
    assert shown["usable"] is True
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_newer_file_whose_author_is_blank_keeps_the_empty_author_list(workspace) -> None:
    """A blank author is not an author. The empty list stays empty and nothing is invented."""
    seq = open_sequence()
    first = _authorless_ready(seq)
    _gathered_gains(seq, "plain", author="   ")
    locator = _opened_file(seq, "plain.md", "A newer file whose author field is blank.\n")

    _presented(seq, "plain")

    assert _record(seq, "plain")["file_sha256"] == file_sha256(workspace_root() / locator)

    after = _entry(seq, "plain")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["author"] == ""
    assert after["authors"] == []
    assert after["in_text"] == ""
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_newer_file_that_names_another_author_keeps_the_stored_author_list(workspace) -> None:
    """A filled list is kept when a later file names a different author, the same keep rule a supply has."""
    seq = open_sequence()
    first = _refresh_ready(seq)
    digest = _record(seq, "keith")["file_sha256"]

    _gathered_gains(seq, "keith", author="Keith, A. and Smith, C.")
    locator = _opened_file(seq, "keith.md", "A newer file that names a second author.\n")
    shown = _presented(seq, "keith")

    assert _record(seq, "keith")["file_sha256"] == file_sha256(workspace_root() / locator)
    assert _record(seq, "keith")["file_sha256"] != digest
    assert _record(seq, "keith")["author"] == "Keith, A. and Smith, C."

    after = _entry(seq, "keith")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["author"] == "Keith, A. and Smith, C."
    assert after["in_text"] == "(Keith and Smith, 2026)"
    assert after["reference"].startswith("Keith, A. and Smith, C. (2026)")
    assert after["authors"] == first["authors"]
    assert shown["usable"] is True
    assert shown["conflict"] == ""
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_missing_research_note_leaves_the_empty_author_list_alone(workspace) -> None:
    """The refresh reads an entry whose note is on disk. No note, no refresh write, no fill."""
    seq = open_sequence()
    _authorless_ready(seq)
    digest = _record(seq, "plain")["file_sha256"]
    before = _path(seq).read_text(encoding="utf-8")
    (work_dir(seq) / "output" / "reviews" / "plain-note.md").unlink()

    _gathered_gains(seq, "plain", author="Bengtsson, M.")
    _opened_file(seq, "plain.md", "A newer file for a paper whose note has gone.\n")
    shown = _presented(seq, "plain")

    assert _record(seq, "plain")["file_sha256"] == digest
    assert _path(seq).read_text(encoding="utf-8") == before
    assert shown["gap"]
    assert shown["usable"] is False

    after = _entry(seq, "plain")
    assert after["short_id"] == "S1"
    assert after["author"] == ""
    assert after["authors"] == []
    assert workspace is not None


def test_a_newer_file_fills_an_empty_author_list_from_structured_names_or_an_authors_list(
    workspace,
) -> None:
    """Names on the opened source fill an empty list when the display author is absent.

    The stage 4b supply already fills from an authors list or from structured
    names with no display author. The official refresh is that later save, so
    the same opened source fills the list, and the refresh writes.
    """
    seq = open_sequence()
    first = _authorless_ready(seq, "roster")
    structured = _source(
        "named",
        locator=_opened_file(seq, "named.md", "The first file for structured names.\n"),
        year="2018",
        title="A paper whose names arrive structured",
    )
    receive_sources(seq, [structured], {"named": _note(seq, "named-note", "The second note.\n")})
    _gathered(seq, [*_gathered_rows(seq), structured])
    load_citation_list(seq)
    assert [item["short_id"] for item in _stored(seq)["entries"]] == ["S1", "S2"]
    assert [item["authors"] for item in _stored(seq)["entries"]] == [[], []]
    roster_digest = _record(seq, "roster")["file_sha256"]
    named_digest = _record(seq, "named")["file_sha256"]
    before = _path(seq).read_text(encoding="utf-8")

    _gathered_gains(seq, "roster", authors=["Grace Hopper", "Ada Lovelace"])
    _gathered_gains(
        seq,
        "named",
        authors=[
            {"family": "Bengtsson", "given": "Malin"},
            {"family": "Lovelace", "given": "Ada"},
        ],
    )
    roster_locator = _opened_file(seq, "roster.md", "A newer file whose names arrive as a list.\n")
    named_locator = _opened_file(seq, "named.md", "A newer file whose names arrive structured.\n")
    roster_shown = _presented(seq, "roster")
    named_shown = _presented(seq, "named")

    assert _record(seq, "roster")["file_sha256"] == file_sha256(workspace_root() / roster_locator)
    assert _record(seq, "roster")["file_sha256"] != roster_digest
    assert _record(seq, "named")["file_sha256"] == file_sha256(workspace_root() / named_locator)
    assert _record(seq, "named")["file_sha256"] != named_digest
    assert _record(seq, "roster")["author"] == ""
    assert _record(seq, "named")["author"] == ""
    assert _note_record(seq, "roster-note")["author"] == ""
    assert _note_record(seq, "named-note")["author"] == ""
    assert _path(seq).read_text(encoding="utf-8") != before

    after = {item["source_id"]: item for item in _stored(seq)["entries"]}
    assert after["roster"]["short_id"] == first["short_id"] == "S1"
    assert after["roster"]["author"] == ""
    assert after["roster"]["authors"] == [
        {"family": "Hopper", "given": "Grace"},
        {"family": "Lovelace", "given": "Ada"},
    ]
    assert after["roster"]["in_text"] == ""
    assert after["roster"]["reference"].startswith("(2019)")
    assert "Hopper" not in after["roster"]["reference"]
    assert after["named"]["short_id"] == "S2"
    assert after["named"]["author"] == ""
    assert after["named"]["authors"] == [
        {"family": "Bengtsson", "given": "Malin"},
        {"family": "Lovelace", "given": "Ada"},
    ]
    assert after["named"]["in_text"] == ""
    assert after["named"]["reference"].startswith("(2018)")
    assert "Bengtsson" not in after["named"]["reference"]
    assert _stored(seq)["short_ids_issued"] == 2
    assert roster_shown["usable"] is True
    assert named_shown["usable"] is True
    assert roster_shown["conflict"] == ""
    assert named_shown["conflict"] == ""
    assert workspace is not None


def test_a_newer_file_fills_an_empty_author_list_from_an_organisation(workspace) -> None:
    """An organisation on the opened source fills the empty list. Its display name is unread."""
    seq = open_sequence()
    first = _authorless_ready(seq, "org")
    digest = _record(seq, "org")["file_sha256"]
    before = _path(seq).read_text(encoding="utf-8")

    _gathered_gains(
        seq,
        "org",
        authors={"organization": "Royal Society", "display_name": "Mary Jackson"},
    )
    locator = _opened_file(seq, "org.md", "A newer file from an organisation.\n")
    shown = _presented(seq, "org")

    assert _record(seq, "org")["file_sha256"] == file_sha256(workspace_root() / locator)
    assert _record(seq, "org")["file_sha256"] != digest
    assert _record(seq, "org")["author"] == ""
    assert _note_record(seq, "org-note")["author"] == ""
    assert _path(seq).read_text(encoding="utf-8") != before

    after = _entry(seq, "org")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["author"] == ""
    assert after["authors"] == [{"organisation": "Royal Society"}]
    assert after["in_text"] == ""
    assert "Jackson" not in after["reference"]
    assert "Royal Society" not in after["reference"]
    assert shown["usable"] is True
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_newer_file_fills_an_empty_author_list_from_a_family_name(workspace) -> None:
    """A family name on the opened source fills the empty list. A display name beside it is unread."""
    seq = open_sequence()
    first = _authorless_ready(seq, "family")
    digest = _record(seq, "family")["file_sha256"]
    before = _path(seq).read_text(encoding="utf-8")

    _gathered_gains(
        seq,
        "family",
        authors=[{"family": "Lovelace", "display_name": "Mary Jackson"}],
    )
    locator = _opened_file(seq, "family.md", "A newer file with a family name only.\n")
    _presented(seq, "family")

    assert _record(seq, "family")["file_sha256"] == file_sha256(workspace_root() / locator)
    assert _record(seq, "family")["file_sha256"] != digest
    assert _path(seq).read_text(encoding="utf-8") != before

    after = _entry(seq, "family")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["author"] == ""
    assert after["authors"] == [{"family": "Lovelace"}]
    assert after["in_text"] == ""
    assert "Jackson" not in after["reference"]
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_newer_file_fills_an_empty_author_list_from_a_name_inside_blank_fields(
    workspace,
) -> None:
    """Blank family and given are not names. The display name inside those fields is the author."""
    seq = open_sequence()
    first = _authorless_ready(seq, "blanked")
    digest = _record(seq, "blanked")["file_sha256"]
    before = _path(seq).read_text(encoding="utf-8")

    _gathered_gains(
        seq,
        "blanked",
        authors=[{"family": " ", "given": "", "display_name": "Grace Hopper"}],
    )
    locator = _opened_file(seq, "blanked.md", "A newer file whose structured fields are blank.\n")
    _presented(seq, "blanked")

    assert _record(seq, "blanked")["file_sha256"] == file_sha256(workspace_root() / locator)
    assert _record(seq, "blanked")["file_sha256"] != digest
    assert _record(seq, "blanked")["author"] == ""
    assert _path(seq).read_text(encoding="utf-8") != before

    after = _entry(seq, "blanked")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["author"] == ""
    assert after["authors"] == [{"family": "Hopper", "given": "Grace"}]
    assert after["in_text"] == ""
    assert "Hopper" not in after["reference"]
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_newer_file_replaces_the_author_list_from_structured_names_with_no_display_author(
    workspace,
) -> None:
    """Structured names replace a stored list. With no display author, the official author clears."""
    seq = open_sequence()
    first = _refresh_ready(seq)
    digest = _record(seq, "keith")["file_sha256"]
    state = load_state(seq)
    state["research"]["summary"]["sources"][0].pop("author")
    save_state(seq, state)
    _gathered_gains(
        seq,
        "keith",
        authors=[{"family": "Jackson", "given": "Mary", "display_name": "Ada Lovelace"}],
    )
    locator = _opened_file(seq, "keith.md", "A newer file whose names are structured.\n")
    shown = _presented(seq, "keith")

    assert _record(seq, "keith")["file_sha256"] == file_sha256(workspace_root() / locator)
    assert _record(seq, "keith")["file_sha256"] != digest
    assert _record(seq, "keith")["author"] == ""

    after = _entry(seq, "keith")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["author"] == ""
    assert after["authors"] == [{"family": "Jackson", "given": "Mary"}]
    assert after["in_text"] == ""
    assert after["reference"].startswith("(2026)")
    assert "Jackson" not in after["reference"]
    assert "Lovelace" not in after["reference"]
    assert shown["usable"] is True
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_newer_file_keeps_the_official_author_when_structured_names_replace_the_list(
    workspace,
) -> None:
    """Structured names replace the list. The display author still refreshes the official author."""
    seq = open_sequence()
    first = _refresh_ready(seq)
    digest = _record(seq, "keith")["file_sha256"]
    _gathered_gains(
        seq,
        "keith",
        author="Ada Lovelace",
        authors=[{"family": "Jackson", "given": "Mary", "display_name": "Ada Lovelace"}],
    )
    locator = _opened_file(
        seq, "keith.md", "A newer file with a display author and structured names.\n"
    )
    shown = _presented(seq, "keith")

    assert _record(seq, "keith")["file_sha256"] == file_sha256(workspace_root() / locator)
    assert _record(seq, "keith")["file_sha256"] != digest
    assert _record(seq, "keith")["author"] == "Ada Lovelace"

    after = _entry(seq, "keith")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["author"] == "Ada Lovelace"
    assert after["authors"] == [{"family": "Jackson", "given": "Mary"}]
    assert after["in_text"] == "(Ada Lovelace, 2026)"
    assert after["reference"].startswith("Ada Lovelace (2026)")
    assert "Jackson" not in after["reference"]
    assert shown["usable"] is True
    assert shown["conflict"] == ""
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_newer_file_fills_from_an_authors_list_ahead_of_the_display_author(workspace) -> None:
    """An authors list is the look-up. The display author still refreshes the official author."""
    seq = open_sequence()
    first = _authorless_ready(seq)
    digest = _record(seq, "plain")["file_sha256"]
    before = _path(seq).read_text(encoding="utf-8")
    _gathered_gains(
        seq,
        "plain",
        author="Mary Jackson",
        authors=["Grace Hopper", "Ada Lovelace"],
    )
    locator = _opened_file(seq, "plain.md", "A newer file with a list and a display author.\n")
    shown = _presented(seq, "plain")

    assert _record(seq, "plain")["file_sha256"] == file_sha256(workspace_root() / locator)
    assert _record(seq, "plain")["file_sha256"] != digest
    assert _record(seq, "plain")["author"] == "Mary Jackson"
    assert _path(seq).read_text(encoding="utf-8") != before

    after = _entry(seq, "plain")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["author"] == "Mary Jackson"
    assert after["authors"] == [
        {"family": "Hopper", "given": "Grace"},
        {"family": "Lovelace", "given": "Ada"},
    ]
    assert after["in_text"] == "(Mary Jackson, 2019)"
    assert after["reference"].startswith("Mary Jackson (2019)")
    assert "Hopper" not in after["reference"]
    assert shown["usable"] is True
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_newer_file_keeps_a_stored_author_list_when_the_source_brings_only_name_strings(
    workspace,
) -> None:
    """A list of name strings is not structured, so a stored list stays. No display author clears it."""
    seq = open_sequence()
    first = _refresh_ready(seq)
    digest = _record(seq, "keith")["file_sha256"]
    state = load_state(seq)
    state["research"]["summary"]["sources"][0].pop("author")
    save_state(seq, state)
    _gathered_gains(seq, "keith", authors=["Mary Jackson"])
    locator = _opened_file(seq, "keith.md", "A newer file whose names are a list of strings.\n")
    _presented(seq, "keith")

    assert _record(seq, "keith")["file_sha256"] == file_sha256(workspace_root() / locator)
    assert _record(seq, "keith")["file_sha256"] != digest
    assert _record(seq, "keith")["author"] == ""

    after = _entry(seq, "keith")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["author"] == ""
    assert after["authors"] == first["authors"]
    assert after["in_text"] == ""
    assert after["reference"].startswith("(2026)")
    assert "Jackson" not in after["reference"]
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_structured_names_without_a_newer_file_leave_the_empty_author_list_alone(
    workspace,
) -> None:
    """The fill rides on the refresh write. Names with no newer file write nothing."""
    seq = open_sequence()
    _authorless_ready(seq, "roster")
    structured = _source(
        "named",
        locator=_opened_file(seq, "named.md", "The first file for structured names.\n"),
        year="2018",
        title="A paper whose names arrive structured",
    )
    receive_sources(seq, [structured], {"named": _note(seq, "named-note", "The second note.\n")})
    _gathered(seq, [*_gathered_rows(seq), structured])
    load_citation_list(seq)
    roster_digest = _record(seq, "roster")["file_sha256"]
    named_digest = _record(seq, "named")["file_sha256"]
    before = _path(seq).read_text(encoding="utf-8")

    _gathered_gains(seq, "roster", authors=["Grace Hopper", "Ada Lovelace"])
    _gathered_gains(
        seq,
        "named",
        authors=[{"family": "Bengtsson", "given": "Malin"}],
    )
    shown_roster = _presented(seq, "roster")
    shown_named = _presented(seq, "named")

    assert _record(seq, "roster")["file_sha256"] == roster_digest
    assert _record(seq, "named")["file_sha256"] == named_digest
    assert _record(seq, "roster")["author"] == ""
    assert _record(seq, "named")["author"] == ""
    assert _path(seq).read_text(encoding="utf-8") == before

    after = {item["source_id"]: item for item in _stored(seq)["entries"]}
    assert after["roster"]["authors"] == []
    assert after["roster"]["author"] == ""
    assert after["named"]["authors"] == []
    assert after["named"]["author"] == ""
    assert shown_roster["usable"] is True
    assert shown_named["usable"] is True
    assert workspace is not None


def test_a_second_newer_file_keeps_the_author_list_filled_from_structured_names(
    workspace,
) -> None:
    """A list filled from structured names is stored, so the next newer file keeps it."""
    seq = open_sequence()
    first = _authorless_ready(seq)
    _gathered_gains(
        seq,
        "plain",
        authors=[{"family": "Bengtsson", "given": "Malin"}],
    )
    _opened_file(seq, "plain.md", "The file that first carried structured names.\n")
    _presented(seq, "plain")
    filled = _entry(seq, "plain")
    assert filled["authors"] == [{"family": "Bengtsson", "given": "Malin"}]
    assert filled["author"] == ""
    filled_digest = _record(seq, "plain")["file_sha256"]

    locator = _opened_file(seq, "plain.md", "One more file, and the names are still structured.\n")
    _presented(seq, "plain")

    again = _record(seq, "plain")["file_sha256"]
    assert again == file_sha256(workspace_root() / locator)
    assert again != filled_digest

    after = _entry(seq, "plain")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["author"] == ""
    assert after["authors"] == filled["authors"]
    assert after["in_text"] == ""
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_later_file_keeps_the_author_list_after_the_structured_names_are_gone(
    workspace,
) -> None:
    """Once the list is filled, a newer file whose source no longer has names keeps it."""
    seq = open_sequence()
    first = _authorless_ready(seq)
    _gathered_gains(seq, "plain", authors=["Grace Hopper"])
    _opened_file(seq, "plain.md", "The file that first carried a name.\n")
    _presented(seq, "plain")
    filled = _entry(seq, "plain")
    assert filled["authors"] == [{"family": "Hopper", "given": "Grace"}]
    filled_digest = _record(seq, "plain")["file_sha256"]

    state = load_state(seq)
    state["research"]["summary"]["sources"][0].pop("authors")
    save_state(seq, state)
    locator = _opened_file(seq, "plain.md", "A later file whose source has no names.\n")
    _presented(seq, "plain")

    assert _record(seq, "plain")["file_sha256"] == file_sha256(workspace_root() / locator)
    assert _record(seq, "plain")["file_sha256"] != filled_digest
    assert _record(seq, "plain")["author"] == ""

    after = _entry(seq, "plain")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["author"] == ""
    assert after["authors"] == filled["authors"]
    assert after["in_text"] == ""
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_newer_file_under_a_new_source_id_fills_from_an_authors_list(workspace) -> None:
    """A refresh linked by locator takes the newer source id and fills from the authors list."""
    seq = open_sequence()
    first = _authorless_ready(seq)
    state = load_state(seq)
    state["research"]["summary"]["sources"][0]["id"] = "plain-renamed"
    save_state(seq, state)
    _gathered_gains(seq, "plain-renamed", authors=["Grace Hopper", "Ada Lovelace"])
    locator = _opened_file(seq, "plain.md", "A newer file under a renamed gathered source.\n")
    shown = _presented(seq, "plain-renamed")

    assert _record(seq, "plain-renamed")["file_sha256"] == file_sha256(workspace_root() / locator)
    assert _record(seq, "plain-renamed")["author"] == ""
    assert [item["source_id"] for item in _stored(seq)["entries"]] == ["plain-renamed"]

    after = _entry(seq, "plain-renamed")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["author"] == ""
    assert after["authors"] == [
        {"family": "Hopper", "given": "Grace"},
        {"family": "Lovelace", "given": "Ada"},
    ]
    assert after["in_text"] == ""
    assert shown["usable"] is True
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_newer_file_fills_only_the_entry_whose_source_carries_names(workspace) -> None:
    """Two empty lists: the newer files fill only the entry whose source carries names."""
    seq = open_sequence()
    first = _authorless_ready(seq)
    second = _source(
        "other",
        locator=_opened_file(seq, "other.md", "The first file for a second authorless paper.\n"),
        year="2021",
        title="A second paper with no named author",
    )
    receive_sources(seq, [second], {"other": _note(seq, "other-note", "The second note.\n")})
    _gathered(seq, [*_gathered_rows(seq), second])
    load_citation_list(seq)
    assert [item["authors"] for item in _stored(seq)["entries"]] == [[], []]
    other_digest = _record(seq, "other")["file_sha256"]

    _gathered_gains(
        seq,
        "plain",
        authors=[{"family": "Bengtsson", "given": "Malin"}],
    )
    plain_locator = _opened_file(seq, "plain.md", "A newer file with structured names now.\n")
    other_locator = _opened_file(seq, "other.md", "A newer file that still has no names.\n")
    _presented(seq, "plain")
    _presented(seq, "other")

    assert _record(seq, "plain")["file_sha256"] == file_sha256(workspace_root() / plain_locator)
    assert _record(seq, "other")["file_sha256"] == file_sha256(workspace_root() / other_locator)
    assert _record(seq, "other")["file_sha256"] != other_digest
    assert _record(seq, "other")["author"] == ""

    after = {item["source_id"]: item for item in _stored(seq)["entries"]}
    assert after["plain"]["short_id"] == first["short_id"] == "S1"
    assert after["plain"]["authors"] == [{"family": "Bengtsson", "given": "Malin"}]
    assert after["plain"]["author"] == ""
    assert after["other"]["short_id"] == "S2"
    assert after["other"]["authors"] == []
    assert after["other"]["author"] == ""
    assert _stored(seq)["short_ids_issued"] == 2
    assert workspace is not None


def test_a_newer_file_fills_structured_names_when_the_source_has_no_year(workspace) -> None:
    """The author list fills from the structured names alone. A missing year leaves the short form empty."""
    seq = open_sequence()
    first = _authorless_ready(seq)
    state = load_state(seq)
    state["research"]["summary"]["sources"][0].pop("year")
    save_state(seq, state)
    _gathered_gains(seq, "plain", authors=[{"family": "Bengtsson", "given": "Malin"}])
    locator = _opened_file(seq, "plain.md", "A newer file with structured names and no year.\n")
    _presented(seq, "plain")

    assert _record(seq, "plain")["file_sha256"] == file_sha256(workspace_root() / locator)

    after = _entry(seq, "plain")
    assert after["short_id"] == first["short_id"] == "S1"
    assert after["authors"] == [{"family": "Bengtsson", "given": "Malin"}]
    assert after["author"] == ""
    assert after["year"] == ""
    assert after["in_text"] == ""
    assert _stored(seq)["short_ids_issued"] == 1
    assert workspace is not None


def test_a_newer_file_whose_authors_are_blank_keeps_the_empty_author_list(workspace) -> None:
    """A blank authors list is not names. The empty list stays empty and nothing is invented."""
    seq = open_sequence()
    _authorless_ready(seq, "empty")
    spaces = _source(
        "spaces",
        locator=_opened_file(seq, "spaces.md", "The first file for a blank name string.\n"),
        year="2018",
        title="A paper whose name string is blank",
    )
    fields = _source(
        "fields",
        locator=_opened_file(seq, "fields.md", "The first file for blank structured fields.\n"),
        year="2017",
        title="A paper whose structured fields are blank",
    )
    receive_sources(
        seq,
        [spaces, fields],
        {
            "spaces": _note(seq, "spaces-note", "The second note.\n"),
            "fields": _note(seq, "fields-note", "The third note.\n"),
        },
    )
    _gathered(seq, [*_gathered_rows(seq), spaces, fields])
    load_citation_list(seq)
    assert [item["authors"] for item in _stored(seq)["entries"]] == [[], [], []]
    before = _path(seq).read_text(encoding="utf-8")
    digests = {ident: _record(seq, ident)["file_sha256"] for ident in ("empty", "spaces", "fields")}

    _gathered_gains(seq, "empty", authors=[])
    _gathered_gains(seq, "spaces", authors=["   "])
    _gathered_gains(seq, "fields", authors=[{"family": " ", "given": ""}])
    locators = {
        "empty": _opened_file(seq, "empty.md", "A newer file whose authors list is empty.\n"),
        "spaces": _opened_file(seq, "spaces.md", "A newer file whose name string is blank.\n"),
        "fields": _opened_file(
            seq, "fields.md", "A newer file whose structured fields are blank.\n"
        ),
    }
    for ident in ("empty", "spaces", "fields"):
        _presented(seq, ident)

    for ident, locator in locators.items():
        assert _record(seq, ident)["file_sha256"] == file_sha256(workspace_root() / locator)
        assert _record(seq, ident)["file_sha256"] != digests[ident]
        assert _record(seq, ident)["author"] == ""
    assert _path(seq).read_text(encoding="utf-8") == before

    after = {item["source_id"]: item for item in _stored(seq)["entries"]}
    assert after["empty"]["short_id"] == "S1"
    assert after["spaces"]["short_id"] == "S2"
    assert after["fields"]["short_id"] == "S3"
    assert [after[ident]["authors"] for ident in ("empty", "spaces", "fields")] == [[], [], []]
    assert [after[ident]["author"] for ident in ("empty", "spaces", "fields")] == ["", "", ""]
    assert [after[ident]["in_text"] for ident in ("empty", "spaces", "fields")] == ["", "", ""]
    assert _stored(seq)["short_ids_issued"] == 3
    assert workspace is not None


def test_a_missing_research_note_leaves_structured_names_off_the_empty_author_list(
    workspace,
) -> None:
    """The refresh reads an entry whose note is on disk. No note, no refresh write, no fill."""
    seq = open_sequence()
    _authorless_ready(seq)
    digest = _record(seq, "plain")["file_sha256"]
    before = _path(seq).read_text(encoding="utf-8")
    (work_dir(seq) / "output" / "reviews" / "plain-note.md").unlink()

    _gathered_gains(
        seq,
        "plain",
        authors=[{"family": "Bengtsson", "given": "Malin"}],
    )
    _opened_file(seq, "plain.md", "A newer file for a paper whose note has gone.\n")
    shown = _presented(seq, "plain")

    assert _record(seq, "plain")["file_sha256"] == digest
    assert _path(seq).read_text(encoding="utf-8") == before
    assert shown["gap"]
    assert shown["usable"] is False

    after = _entry(seq, "plain")
    assert after["short_id"] == "S1"
    assert after["author"] == ""
    assert after["authors"] == []
    assert workspace is not None
