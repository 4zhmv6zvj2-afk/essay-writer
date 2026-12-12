"""Short ids and structured authors on the citation list.

Records come from the look-up fixtures, the cite sample, and the two recorded
runs. A short id is assigned when the list is saved, then kept. Authors are
copied from the look-up fields on the source being saved. An empty author
list is filled when a later save brings an author or structured names.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from helpers import ESSAY, TOPIC, card_digest_for, marker_source, open_sequence, write_upload

from essay_writer.citations import not_in_sources
from essay_writer.research import saved_sources, sources
from essay_writer.research.research import essay_research_full, essay_research_summary
from essay_writer.research.saved_sources import all_gathered, receive_sources
from essay_writer.research.sources import same_source, stored_authors, structured_authors
from essay_writer.server import HANDLERS
from essay_writer.shells import front_office
from essay_writer.word import draft_record
from essay_writer.workspace.paths import work_dir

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
    return _load(work_dir(seq) / "sources.json")


def _module(brief: str) -> str:
    root = RUNS / brief / "Essay-writer"
    names = sorted(
        path.name for path in root.iterdir() if path.is_dir() and (path / "brief.md").is_file()
    )
    assert len(names) == 1
    return names[0]


def _mount_run(workspace: Path, brief: str) -> str:
    source = RUNS / brief
    for name in ("Essay-writer", "uploads"):
        folder = source / name
        if folder.is_dir():
            shutil.copytree(folder, workspace / name, dirs_exist_ok=True)
    mod = _module(brief)
    old_seq = workspace / "Essay-writer" / mod / "sequences"
    new_ver = workspace / "Essay-writer" / mod / "versions"
    if old_seq.is_dir() and not new_ver.exists():
        old_seq.rename(new_ver)
    return f"{mod}-1"


def _strip_saved_fields(record: dict) -> dict:
    stripped = json.loads(json.dumps(record))
    stripped.pop("short_ids_issued", None)
    for entry in stripped["entries"]:
        entry.pop("short_id", None)
        entry.pop("authors", None)
    return stripped


def _sources_being_saved(seq: str, entries: list[dict]) -> list[dict]:
    """Sources the stage 4b save can see. No look-up row is invented for a test."""
    gathered = [item for item in all_gathered(seq) if isinstance(item, dict)]
    if gathered:
        return gathered
    sources: list[dict] = []
    for entry in entries:
        sources.append(
            {
                "id": entry.get("source_id") or "",
                "locator": entry.get("locator") or "",
                "author": entry.get("author") or "",
                "year": entry.get("year") or "",
                "title": entry.get("title") or "",
                "doi": entry.get("doi") or "",
            }
        )
    return sources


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
    path = work_dir(seq) / "sources.json"
    first = path.read_text(encoding="utf-8")
    again = _saved(seq, list(reversed(sources)))
    assert path.read_text(encoding="utf-8") == first
    assert [entry["short_id"] for entry in again["entries"]] == [
        f"S{number}" for number in range(1, len(sources) + 1)
    ]
    assert workspace.is_dir()


def test_a_removed_short_id_is_not_reused(workspace) -> None:
    """A short id that left the list is not given to that work again, or to a new one."""
    seq = open_sequence()
    official = _load(OFFICIAL)
    paywall = _load(PAYWALL)
    rows = [
        official["openalex"][0],
        official["openalex"][2],
        official["consensus"][0],
        paywall["openalex"][0],
    ]
    sources = [_source_from_row(row, index + 1) for index, row in enumerate(rows)]
    listed = _saved(seq, sources[:3])
    assert [entry["short_id"] for entry in listed["entries"]] == ["S1", "S2", "S3"]
    listed["entries"] = [listed["entries"][0], listed["entries"][2]]
    path = work_dir(seq) / "sources.json"
    path.write_text(_canonical(listed), encoding="utf-8")
    again = _saved(seq, [sources[1], sources[3]])
    by_title = {entry["title"]: entry["short_id"] for entry in again["entries"]}
    assert by_title[rows[0]["title"]] == "S1"
    assert by_title[rows[2]["title"]] == "S3"
    assert by_title[rows[1]["title"]] == "S4"
    assert by_title[rows[3]["title"]] == "S5"
    assert "S2" not in by_title.values()
    assert again["short_ids_issued"] == 5
    snapshot = path.read_text(encoding="utf-8")
    _saved(seq, [sources[1], sources[3]])
    assert path.read_text(encoding="utf-8") == snapshot
    assert workspace.is_dir()


def test_structured_lookup_authors_are_copied(workspace) -> None:
    """Family and given, or an organisation, are copied. A display name is not parsed."""
    original = _load(OFFICIAL)
    ada = original["openalex"][0]["authors"][0]
    mary = original["openalex"][2]["authors"][0]
    grace = original["consensus"][0]["authors"][0]
    changed = _load(STRUCTURED)
    author = changed["openalex"][0]["authors"][0]
    assert author["display_name"] == mary
    assert structured_authors(author) == [{"family": "Lovelace", "given": "Ada"}]
    assert structured_authors({"organisation": ada, "display_name": mary}) == [
        {"organisation": ada}
    ]
    assert structured_authors({"organization": grace, "display_name": mary}) == [
        {"organisation": grace}
    ]
    assert structured_authors({"family": "Lovelace", "display_name": "Mary Jackson"}) == [
        {"family": "Lovelace"}
    ]
    assert structured_authors({"family": " ", "given": "", "display_name": "Grace Hopper"}) == [
        {"family": "Hopper", "given": "Grace"}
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
    american = {
        "id": "org-2",
        "title": "A society note",
        "year": "2017",
        "authors": {"organization": grace, "display_name": mary},
        "author": mary,
        "locator": "uploads/MOD1004AA/org-2.md",
    }
    mixed = {
        "id": "mixed-1",
        "title": "A mixed name list",
        "year": "2016",
        "authors": [
            {"family": "Lovelace", "given": "Ada", "display_name": mary},
            grace,
        ],
        "author": mary,
        "locator": "uploads/MOD1004AA/mixed-1.md",
    }
    family_only = {
        "id": "family-1",
        "title": "A family-only name",
        "year": "2015",
        "authors": [{"family": "Lovelace", "display_name": mary}],
        "author": mary,
        "locator": "uploads/MOD1004AA/family-1.md",
    }
    blank_fields = {
        "id": "blank-fields-1",
        "title": "Blank structured fields",
        "year": "2014",
        "authors": [{"family": " ", "given": "", "display_name": grace}],
        "author": mary,
        "locator": "uploads/MOD1004AA/blank-fields-1.md",
    }
    listed = _saved(seq, [person, organisation, american, mixed, family_only, blank_fields])
    assert listed["entries"][0]["authors"] == [{"family": "Lovelace", "given": "Ada"}]
    assert listed["entries"][0]["author"] == mary
    assert listed["entries"][1]["authors"] == [{"organisation": ada}]
    assert listed["entries"][1]["author"] == mary
    assert listed["entries"][2]["authors"] == [{"organisation": grace}]
    assert listed["entries"][2]["author"] == mary
    assert listed["entries"][3]["authors"] == [
        {"family": "Lovelace", "given": "Ada"},
        {"family": "Hopper", "given": "Grace"},
    ]
    assert listed["entries"][4]["authors"] == [{"family": "Lovelace"}]
    assert listed["entries"][5]["authors"] == [{"family": "Hopper", "given": "Grace"}]
    assert [entry["short_id"] for entry in listed["entries"]] == [
        "S1",
        "S2",
        "S3",
        "S4",
        "S5",
        "S6",
    ]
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
    path = work_dir(seq) / "sources.json"
    first = path.read_text(encoding="utf-8")
    _saved(seq, sources)
    assert path.read_text(encoding="utf-8") == first
    assert workspace.is_dir()


def test_a_later_save_fills_an_empty_author_list(workspace) -> None:
    """A first save with no author stores an empty list. A later save fills that list."""
    seq = open_sequence()
    blank = {
        "id": "blank-1",
        "title": "A paper with no author yet",
        "year": "2020",
        "locator": "uploads/MOD1004AA/blank-1.md",
    }
    listed_names = {
        "id": "blank-2",
        "title": "A paper whose names arrive as a list",
        "year": "2019",
        "locator": "uploads/MOD1004AA/blank-2.md",
    }
    named = {
        "id": "named-1",
        "title": "A paper that already has an author",
        "year": "2021",
        "author": "Ada Lovelace",
        "locator": "uploads/MOD1004AA/named-1.md",
    }
    listed = _saved(seq, [blank, listed_names, named])
    assert listed["entries"][0]["author"] == ""
    assert listed["entries"][0]["authors"] == []
    assert listed["entries"][1]["authors"] == []
    assert listed["entries"][2]["authors"] == [{"family": "Lovelace", "given": "Ada"}]
    assert [entry["short_id"] for entry in listed["entries"]] == ["S1", "S2", "S3"]

    filled = _saved(
        seq,
        [
            {**blank, "author": "Malin Bengtsson"},
            {**listed_names, "authors": ["Grace Hopper", "Ada Lovelace"]},
        ],
    )
    assert filled["entries"][0]["authors"] == [{"family": "Bengtsson", "given": "Malin"}]
    assert filled["entries"][0]["author"] == ""
    assert filled["entries"][0]["short_id"] == "S1"
    assert filled["entries"][1]["authors"] == [
        {"family": "Hopper", "given": "Grace"},
        {"family": "Lovelace", "given": "Ada"},
    ]
    assert filled["entries"][1]["author"] == ""
    assert filled["entries"][1]["short_id"] == "S2"
    assert filled["entries"][2]["short_id"] == "S3"
    assert filled["entries"][2]["authors"] == [{"family": "Lovelace", "given": "Ada"}]
    assert filled["short_ids_issued"] == 3

    kept = _saved(seq, [{**blank, "author": "Mary Jackson"}])
    assert kept["entries"][0]["authors"] == [{"family": "Bengtsson", "given": "Malin"}]
    assert kept["entries"][0]["author"] == ""
    assert kept["entries"][0]["short_id"] == "S1"

    replaced = _saved(
        seq,
        [
            {
                **listed_names,
                "author": "Ada Lovelace",
                "authors": [{"family": "Jackson", "given": "Mary", "display_name": "Ada Lovelace"}],
            }
        ],
    )
    assert replaced["entries"][1]["authors"] == [{"family": "Jackson", "given": "Mary"}]
    assert replaced["entries"][1]["author"] == ""
    assert replaced["entries"][1]["short_id"] == "S2"

    organisation = {
        "id": "org-later",
        "title": "A paper from an organisation",
        "year": "2018",
        "locator": "uploads/MOD1004AA/org-later.md",
    }
    empty_org = _saved(seq, [organisation])
    assert empty_org["entries"][3]["authors"] == []
    assert empty_org["entries"][3]["short_id"] == "S4"
    org_filled = _saved(
        seq,
        [
            {
                **organisation,
                "author": "Mary Jackson",
                "authors": {"organization": "Royal Society", "display_name": "Mary Jackson"},
            }
        ],
    )
    assert org_filled["entries"][3]["authors"] == [{"organisation": "Royal Society"}]
    assert org_filled["entries"][3]["author"] == ""
    assert org_filled["entries"][3]["short_id"] == "S4"
    assert org_filled["short_ids_issued"] == 4

    family_only = {
        "id": "family-later",
        "title": "A paper with a family name only",
        "year": "2017",
        "locator": "uploads/MOD1004AA/family-later.md",
        "authors": [],
        "author": "",
    }
    _saved(seq, [family_only])
    family_filled = _saved(
        seq,
        [
            {
                **family_only,
                "author": "Mary Jackson",
                "authors": [{"family": "Lovelace", "display_name": "Mary Jackson"}],
            }
        ],
    )
    assert family_filled["entries"][4]["authors"] == [{"family": "Lovelace"}]
    assert family_filled["entries"][4]["short_id"] == "S5"

    blank_fields = {
        "id": "blank-fields-later",
        "title": "A paper whose structured fields are blank",
        "year": "2016",
        "locator": "uploads/MOD1004AA/blank-fields-later.md",
    }
    _saved(seq, [blank_fields])
    parsed = _saved(
        seq,
        [
            {
                **blank_fields,
                "authors": [{"family": " ", "given": "", "display_name": "Grace Hopper"}],
            }
        ],
    )
    assert parsed["entries"][5]["authors"] == [{"family": "Hopper", "given": "Grace"}]
    assert parsed["entries"][5]["short_id"] == "S6"

    path = work_dir(seq) / "sources.json"
    snapshot = path.read_text(encoding="utf-8")
    _saved(seq, [blank, listed_names, named, organisation, family_only, blank_fields])
    assert path.read_text(encoding="utf-8") == snapshot
    assert workspace.is_dir()


def test_recorded_lists_gain_the_fields_once(workspace) -> None:
    """Both recorded lists gain the fields through the save, and a second save matches."""
    for brief in BRIEFS:
        seq = _mount_run(workspace, brief)
        path = work_dir(seq) / "sources.json"
        committed_path = next((RUNS / brief).rglob("versions/1/citation-list.json"))
        committed = committed_path.read_text(encoding="utf-8")
        original = json.loads(committed)
        stripped = _strip_saved_fields(original)
        path.write_text(_canonical(stripped), encoding="utf-8")
        sources = _sources_being_saved(seq, stripped["entries"])
        receive_sources(seq, sources, {})
        saved_text = path.read_text(encoding="utf-8")
        saved = json.loads(saved_text)
        assert saved_text == committed
        assert [entry["short_id"] for entry in saved["entries"]] == [
            f"S{number}" for number in range(1, len(saved["entries"]) + 1)
        ]
        assert saved["short_ids_issued"] == len(saved["entries"])
        assert len(saved["entries"]) == len(stripped["entries"])
        for before, after, source in zip(
            stripped["entries"], saved["entries"], sources, strict=True
        ):
            assert same_source(before, source)
            for key, value in before.items():
                assert after[key] == value
            assert set(after) == set(before) | {"short_id", "authors"}
            assert after["authors"] == stored_authors(before, before.get("author"))
        receive_sources(seq, list(reversed(sources)), {})
        assert path.read_text(encoding="utf-8") == saved_text
    assert workspace.is_dir()


def test_the_okavango_list_stays_without_authors(workspace) -> None:
    """Sources saved with no author keep an empty list. No look-up author is invented for them."""
    seq = _mount_run(workspace, "okavango-brief-v1")
    recorded = work_dir(seq) / "citation-list.json"
    path = work_dir(seq) / "sources.json"
    stripped = _strip_saved_fields(json.loads(recorded.read_text(encoding="utf-8")))
    path.write_text(_canonical(stripped), encoding="utf-8")
    sources = _sources_being_saved(seq, stripped["entries"])
    assert all(not source.get("author") for source in sources)
    receive_sources(seq, sources, {})
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert [entry["authors"] for entry in saved["entries"]] == [[] for _ in saved["entries"]]
    assert workspace.is_dir()


def test_the_issue_count_rule_has_one_helper() -> None:
    """The issue count is read by the one helper ``sources`` already ships, and not a second copy."""
    assert saved_sources._issued_count is sources._issued_count
    assert not hasattr(saved_sources, "_issued")
    assert not hasattr(saved_sources, "_previous_entry")


def test_both_shells_share_the_save() -> None:
    """Grok Bot and Grok Build save stage 4b through the same research door."""
    door = "essay_research_full"
    shared = front_office()["handlers"][door]
    assert shared is essay_research_full
    assert shared is HANDLERS[door]


def test_m04_m11_m12_saved_source_fields_and_ids_cannot_be_spoofed(workspace) -> None:
    write_upload(workspace, name="smith.md")
    (workspace / "uploads" / ESSAY / "other.md").write_text(
        "Other paper text with exact sentence.\n",
        encoding="utf-8",
    )
    seq = open_sequence()
    canon_row = marker_source()
    essay_research_summary(seq, TOPIC, "preview", [canon_row])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [canon_row],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    (work_dir(seq) / "sources.json").write_text(
        json.dumps(
            {
                "written": True,
                "entries": [
                    {
                        **canon_row,
                        "id": "src-1",
                        "short_id": "S1",
                        "printed_pages": [12],
                        "field_sources": {"author": "lookup"},
                    }
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    # M04: resolve_saved_sources rejects conflicting metadata and keeps frozen fields intact
    tampered = {
        "id": "src-1",
        "short_id": "S1",
        "locator": "uploads/MOD1004AA/smith.md",
        "author": "Attacker, X.",
        "printed_pages": [999],
        "field_sources": {"author": "model"},
        "custom_extra": "kept-note",
    }
    resolved = draft_record.resolve_saved_sources(seq, [tampered])
    assert len(resolved) == 1
    assert resolved[0]["author"] == "Smith, J."
    assert "printed_pages" not in resolved[0]
    assert "field_sources" not in resolved[0]
    assert resolved[0]["custom_extra"] == "kept-note"

    # M11: conflicting short_id against canonical sources.json is refused
    bad_short, short_issues = not_in_sources.gather_source(
        seq,
        {**canon_row, "short_id": "S9"},
        0,
    )
    assert bad_short is not None or short_issues
    assert any("short_id" in issue["reason"] for issue in short_issues)

    # M12: hijacking another source's id on a different locator is refused
    hijacked, id_issues = not_in_sources.gather_source(
        seq,
        {
            "id": "src-1",
            "locator": "uploads/MOD1004AA/other.md",
            "author": "Other, A.",
            "year": "2021",
            "title": "Other",
            "quote": "Other paper text with exact sentence.",
        },
        0,
    )
    assert hijacked is None
    assert id_issues

    assert (
        sources.same_source(
            {"id": "src-1", "locator": "uploads/MOD1004AA/smith.md"},
            {"id": "src-1", "locator": "uploads/MOD1004AA/other.md"},
        )
        is False
    )
