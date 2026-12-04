"""Short ids and structured authors on the citation list.

Records come from the look-up fixtures, the cite sample, and the two recorded
runs. A short id is assigned when the list is saved, then kept. Authors are
copied from the look-up fields.
"""

from __future__ import annotations

import json
from pathlib import Path

from helpers import open_sequence

from essay_writer.citation_list import receive_sources
from essay_writer.paths import work_dir
from essay_writer.shells import cursor_shell, front_office
from essay_writer.sources import (
    cite_list_with_saved_fields,
    lookup_author_for,
    lookup_rows_in,
    structured_authors,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
RUNS = FIXTURES / "runs"
OFFICIAL = FIXTURES / "lookup-official-fields-v1.json"
PAYWALL = FIXTURES / "lookup-abstract-paywall-v1.json"
STRUCTURED = FIXTURES / "lookup-official-fields-v1-structured-author.json"
DIG_CUTS = FIXTURES / "dig_cuts_similarly_cite_v1.json"
BRIEFS = ("okavango-brief-v1", "synth-mark-brief-v1")
_KNOWN = {
    "Ada Lovelace": {"family": "Lovelace", "given": "Ada"},
    "Mary Jackson": {"family": "Jackson", "given": "Mary"},
    "Grace Hopper": {"family": "Hopper", "given": "Grace"},
}
_TOKENS = {
    "yulius": [{"family": "yulius"}],
    "shiu": [{"family": "shiu"}],
    "a, b and c": [{"family": "a", "given": "b"}, {"family": "c"}],
    "similarly": [{"family": "similarly"}],
}


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _canonical(record: dict) -> str:
    return json.dumps(record, indent=2, ensure_ascii=False) + "\n"


def _rendered(authors: list[dict[str, str]]) -> list[str]:
    names: list[str] = []
    for author in authors:
        if "organisation" in author:
            names.append(author["organisation"])
            continue
        names.append(" ".join(part for part in (author.get("given"), author.get("family")) if part))
    return names


def _rows_from_lookup(payload: dict) -> list[dict]:
    rows: list[dict] = []
    for lane in ("openalex", "consensus"):
        for row in payload[lane]:
            if not isinstance(row, dict) or not isinstance(row.get("title"), str):
                continue
            rows.append(row)
    return rows


def _source_from_row(row: dict, number: int) -> dict:
    authors = row.get("authors")
    year = row.get("publication_year", row.get("publish_year", row.get("year")))
    source: dict = {
        "id": f"lookup-{number}",
        "title": row["title"],
        "locator": f"uploads/MOD1004AA/lookup-{number}.md",
    }
    if isinstance(year, int) and not isinstance(year, bool):
        source["year"] = str(year)
    doi = row.get("doi")
    if isinstance(doi, str) and doi.strip():
        source["doi"] = doi.removeprefix("https://doi.org/")
    if isinstance(authors, list) and authors:
        source["authors"] = authors
        if all(isinstance(name, str) for name in authors):
            source["author"] = " and ".join(authors)
    elif isinstance(authors, dict):
        source["authors"] = authors
    return source


def _token_sources(payload: dict) -> list[dict]:
    sources: list[dict] = []
    seen: set[str] = set()
    for sample in payload["samples"]:
        for token in sample["tokens"]:
            if token in seen:
                continue
            seen.add(token)
            name, year = token.rsplit(", ", 1)
            sources.append(
                {
                    "id": token,
                    "author": name,
                    "year": year,
                    "title": sample["text"],
                    "locator": f"uploads/MOD1004AA/{len(sources)}.md",
                }
            )
    return sources


def _saved(seq: str, sources: list[dict]) -> dict:
    receive_sources(seq, sources, {})
    return _load(work_dir(seq) / "citation-list.json")


def _strip(record: dict) -> dict:
    stripped = json.loads(json.dumps(record))
    stripped.pop("short_ids_issued", None)
    for entry in stripped["entries"]:
        entry.pop("short_id", None)
        entry.pop("authors", None)
    return stripped


def test_lookup_records_keep_ids_and_copy_authors(workspace) -> None:
    """A saved source gets S1, S2, and so on. A later save keeps those ids and the authors."""
    seq = open_sequence()
    sources: list[dict] = []
    expected: list[list[dict[str, str]]] = []
    for path in (OFFICIAL, PAYWALL):
        for row in _rows_from_lookup(_load(path)):
            sources.append(_source_from_row(row, len(sources) + 1))
            authors = row.get("authors")
            if (
                isinstance(authors, list)
                and authors
                and all(isinstance(name, str) for name in authors)
            ):
                copied = [_KNOWN[name] for name in authors if name in _KNOWN]
                expected.append(copied if len(copied) == len(authors) else authors)
            else:
                expected.append([])
    listed = _saved(seq, sources)
    assert [entry["short_id"] for entry in listed["entries"]] == [
        f"S{number}" for number in range(1, len(sources) + 1)
    ]
    assert listed["short_ids_issued"] == len(sources)
    assert len({entry["short_id"] for entry in listed["entries"]}) == len(sources)
    for entry, authors in zip(listed["entries"], expected, strict=True):
        if authors and isinstance(authors[0], dict):
            assert entry["authors"] == authors
            continue
        if authors:
            assert _rendered(entry["authors"]) == authors
            for name, author in zip(authors, entry["authors"], strict=True):
                if " " in name and "," not in name:
                    assert f"{author['given']} {author['family']}" == name
    path = work_dir(seq) / "citation-list.json"
    first = path.read_text(encoding="utf-8")
    again = _saved(seq, list(reversed(sources)))
    assert path.read_text(encoding="utf-8") == first
    assert [entry["short_id"] for entry in again["entries"]] == [
        f"S{number}" for number in range(1, len(sources) + 1)
    ]
    assert workspace.is_dir()


def test_a_removed_short_id_is_not_reused(workspace) -> None:
    """Deleting the last saved source does not give its id to the next source."""
    seq = open_sequence()
    official = _load(OFFICIAL)
    rows = [row for row in official["openalex"] if row.get("authors")]
    sources = [_source_from_row(row, index + 1) for index, row in enumerate(rows)]
    listed = _saved(seq, sources)
    assert [entry["short_id"] for entry in listed["entries"]] == ["S1", "S2"]
    listed["entries"] = [listed["entries"][0]]
    path = work_dir(seq) / "citation-list.json"
    path.write_text(_canonical(listed), encoding="utf-8")
    extra = _source_from_row(official["consensus"][0], 3)
    again = _saved(seq, [extra])
    by_title = {entry["title"]: entry["short_id"] for entry in again["entries"]}
    assert by_title[rows[0]["title"]] == "S1"
    assert by_title[extra["title"]] == "S3"
    assert "S2" not in by_title.values()
    assert again["short_ids_issued"] == 3
    assert workspace.is_dir()


def test_structured_lookup_authors_are_copied(workspace) -> None:
    """Family and given, or an organisation, are copied. A display name is not parsed."""
    original = _load(OFFICIAL)
    ada = original["openalex"][0]["authors"][0]
    mary = original["openalex"][2]["authors"][0]
    changed = _load(STRUCTURED)
    author = changed["openalex"][0]["authors"][0]
    assert author["display_name"] == mary
    assert structured_authors(author) == [{"family": "Lovelace", "given": "Ada"}]
    assert structured_authors({"organisation": ada, "display_name": mary}) == [
        {"organisation": ada}
    ]
    seq = open_sequence()
    person = _source_from_row(changed["openalex"][0], 1)
    person["author"] = mary
    organisation = {
        "id": "org-1",
        "title": original["openalex"][2]["title"],
        "year": "2018",
        "authors": {"organisation": ada, "display_name": mary},
        "author": mary,
        "locator": "uploads/MOD1004AA/org-1.md",
    }
    listed = _saved(seq, [person, organisation])
    assert listed["entries"][0]["authors"] == [{"family": "Lovelace", "given": "Ada"}]
    assert listed["entries"][0]["author"] == mary
    assert listed["entries"][1]["authors"] == [{"organisation": ada}]
    assert listed["entries"][1]["author"] == mary
    assert listed["entries"][0]["short_id"] == "S1"
    assert listed["entries"][1]["short_id"] == "S2"
    assert workspace.is_dir()


def test_cite_samples_keep_ids_and_authors(workspace) -> None:
    """Each recorded cite sample is one saved source. Saving it again keeps the id."""
    sources = _token_sources(_load(DIG_CUTS))
    assert [source["author"] for source in sources] == list(_TOKENS)
    seq = open_sequence()
    listed = _saved(seq, sources)
    assert [entry["short_id"] for entry in listed["entries"]] == ["S1", "S2", "S3", "S4"]
    for entry in listed["entries"]:
        assert entry["authors"] == _TOKENS[entry["author"]]
    path = work_dir(seq) / "citation-list.json"
    first = path.read_text(encoding="utf-8")
    _saved(seq, sources)
    assert path.read_text(encoding="utf-8") == first
    assert workspace.is_dir()


def test_recorded_lists_gain_the_fields_once() -> None:
    """Both recorded citation lists gain the fields, and a second pass is the same file."""
    for brief in BRIEFS:
        path = next((RUNS / brief).rglob("sequences/1/citation-list.json"))
        card = _load(path.parent / "dig-card.json")
        rows = lookup_rows_in(card)
        original_text = path.read_text(encoding="utf-8")
        original = json.loads(original_text)
        assert original_text == _canonical(cite_list_with_saved_fields(original, rows))
        stripped = _strip(original)
        stamped = cite_list_with_saved_fields(stripped, rows)
        assert _canonical(stamped) == original_text
        assert _canonical(cite_list_with_saved_fields(stamped, rows)) == original_text
        assert stamped["short_ids_issued"] == len(stamped["entries"])
        ids = [entry["short_id"] for entry in stamped["entries"]]
        assert ids == [f"S{number}" for number in range(1, len(ids) + 1)]
        assert len(set(ids)) == len(ids)
        for before, after in zip(stripped["entries"], stamped["entries"], strict=True):
            for key, value in before.items():
                assert after[key] == value
            assert set(after) == set(before) | {"short_id", "authors"}
            lookup = lookup_author_for(after, rows)
            assert isinstance(lookup, list)
            assert _rendered(after["authors"]) == lookup


def test_both_shells_share_the_save() -> None:
    """Cursor and Grok Build save the citation list through the same research door."""
    door = "essay.research.full"
    assert cursor_shell()["handlers"][door] is front_office()["handlers"][door]
