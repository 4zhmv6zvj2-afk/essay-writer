"""Cite Them Right citations and reference lines, checked against recorded sources.

Expected lines for the recorded citation lists are the lines already stored,
with a missing year written as "no date". Lookup works use only the fields
recorded on each row.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from helpers import harvard_cite, harvard_reference_entries
from test_recorded_citation_cases import _note, _same_year_sources

from camp_cite.styles.harvard_ctr import (
    format_reference,
    load_style,
    normalize_author,
    style_reference_line,
)

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "tests" / "fixtures" / "runs"
LOOKUPS = (
    ROOT / "tests" / "fixtures" / "lookup-official-fields-v1.json",
    ROOT / "tests" / "fixtures" / "lookup-abstract-paywall-v1.json",
)
LISTS = (
    ("okavango-brief-v1", "PHIL5001HK"),
    ("synth-mark-brief-v1", "SYN6004AA"),
)
SYNTH_DRAFT = (
    RUNS
    / "synth-mark-brief-v1"
    / "Essay-writer"
    / "SYN6004AA"
    / "versions"
    / "1"
    / "tracking"
    / "5.md"
)
RECORDED_CITE = "Saeed and Kersten (2019)"
RECORDED_SOURCE = "doi:10.3390/su11041137"


def _cite(markers: list[dict], sources: list[dict], cited_ids: list[str] | None = None) -> str:
    if cited_ids is None:
        ids = [
            str(m.get("source_id") or m.get("id") or "")
            for m in markers
            if (m.get("source_id") or m.get("id"))
        ]
        # Let harvard_cite raise ValueError for unknown ids while scoping letters to cited markers.
        known = {
            str(s.get(k)) for s in sources for k in ("source_id", "id", "short_id") if s.get(k)
        }
        scoped = [ident for ident in ids if ident in known]
        return harvard_cite(sources, markers, cited_ids=scoped)
    return harvard_cite(sources, markers, cited_ids=cited_ids)


def _ref_lines(cited_ids: list[str], sources: list[dict]) -> list[str]:
    return [entry.text for entry in harvard_reference_entries(sources, cited_ids=cited_ids)]


def _ref_line(source: dict) -> str:
    return format_reference(source).text


def _entries(brief: str, module: str) -> list[dict]:
    path = RUNS / brief / "Essay-writer" / module / "versions" / "1" / "citation-list.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return [dict(entry) for entry in data["entries"]]


def _expected_line(entry: dict) -> str:
    stored = str(entry.get("reference") or "").strip()
    if str(entry.get("year") or "").strip():
        return stored
    title = str(entry.get("title") or "").strip()
    if not str(entry.get("author") or "").strip() and title and stored.startswith(title):
        return f"{title} (no date){stored[len(title) :]}"
    return f"(no date) {stored}"


def _lookup_sources(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    sources: list[dict] = []
    for kind in ("openalex", "consensus"):
        for index, row in enumerate(data[kind]):
            source: dict[str, str] = {
                "source_id": f"{path.stem}-{kind}-{index}",
                "title": row["title"],
            }
            authors = row.get("authors") or []
            if authors:
                source["author"] = " and ".join(authors)
            year = row.get("publication_year", row.get("publish_year"))
            if year:
                source["year"] = str(year)
            doi = row.get("doi") or ""
            if isinstance(doi, str) and doi:
                source["doi"] = doi.removeprefix("https://doi.org/")
            if row.get("journal_name"):
                source["container"] = row["journal_name"]
            if row.get("pages"):
                source["pages"] = row["pages"]
            if row.get("volume"):
                source["volume"] = str(row["volume"])
            url = row.get("pdf_url") or row.get("oa_url") or row.get("url")
            if url:
                source["url"] = url
            sources.append(source)
    return sources


def _builder_line(source: dict) -> str:
    return format_reference(source, missing_year="no date").text


def _introduction() -> str:
    text = SYNTH_DRAFT.read_text(encoding="utf-8")
    start = text.split("\nIntroduction\n", 1)[1]
    return start.split("\nDrivers of sustainability-centric SCM\n", 1)[0]


def test_style_file_names_the_edition_and_its_source() -> None:
    style = load_style()
    assert style["edition"] == "Cite Them Right (13th ed.)"
    assert "Cite Them Right (13th ed.)" in style["source"]
    assert "docs/referencing-harvard.md" in style["source"]
    assert style["et_al_from"] == 4
    assert style["author_and"] == "and"
    assert style["page_single"] == "p."
    assert style["page_range"] == "pp."
    assert style["missing_year"] == "no date"


def test_family_names_pages_organisation_and_a_missing_year() -> None:
    one = {"source_id": "one", "author": "Khan", "year": "2021", "title": "One name"}
    two = {
        "source_id": "two",
        "author": "Muhammad Amad Saeed and Wolfgang Kersten",
        "year": "2019",
        "title": "Two names",
    }
    three = {
        "source_id": "three",
        "author": "Erik Siems and Stefan A. Seuring and Lara Schilling",
        "year": "2022",
        "title": "Three names",
    }
    four = {
        "source_id": "four",
        "author": "Ann Alpha and Bea Beta and Cal Gamma and Dee Delta",
        "year": "2020",
        "title": "Four names",
    }
    initials = {
        "source_id": "initials",
        "author": "Schmidt, J.C., Yackulic, C.B. and Kuhn, E.",
        "year": "2023",
        "title": "Initials",
    }
    org = {
        "source_id": "org",
        "author": "United Nations",
        "organisation": True,
        "year": "1996",
        "title": "An organisational report",
    }
    missing = {"source_id": "missing", "author": "Khan", "title": "No year"}
    sources = [one, two, three, four, initials, org, missing]
    assert _cite([{"source_id": "one"}], sources) == "(Khan, 2021)"
    assert _cite([{"source_id": "one", "form": "narrative"}], sources) == "Khan (2021)"
    assert _cite([{"source_id": "two"}], sources) == "(Saeed and Kersten, 2019)"
    assert _cite([{"source_id": "three"}], sources) == "(Siems, Seuring and Schilling, 2022)"
    assert _cite([{"source_id": "four"}], sources) == "(Alpha et al., 2020)"
    assert _cite([{"source_id": "initials"}], sources) == "(Schmidt, Yackulic and Kuhn, 2023)"
    assert _cite([{"source_id": "org"}], sources) == "(United Nations, 1996)"
    assert _cite([{"source_id": "missing"}], sources) == "(Khan, no date)"
    assert _cite([{"source_id": "one", "page": "32"}], sources) == "(Khan, 2021, p. 32)"
    assert _cite([{"source_id": "one", "page": "31-32"}], sources) == "(Khan, 2021, pp. 31\u201332)"
    assert "(Alpha et al." not in _ref_lines(["four"], sources)[0]
    assert "Alpha, A., Beta, B., Gamma, C. and Delta, D. (2020)" in _ref_lines(["four"], sources)[0]
    assert _ref_lines(["missing"], sources) == [_ref_line({**missing, "year": "no date"})]


def test_several_sources_follow_the_handbook_order() -> None:
    sources = [
        {"source_id": "g", "author": "Gandelsonas", "year": "2002", "title": "Later"},
        {
            "source_id": "u",
            "author": "UNCHS",
            "organisation": True,
            "year": "1996",
            "title": "Habitat",
        },
        {"source_id": "s", "author": "Smith", "year": "1994", "title": "Same year b"},
        {"source_id": "m", "author": "Midgley", "year": "1994", "title": "Same year a"},
    ]
    shown = _cite(
        [{"source_id": "g"}, {"source_id": "u"}, {"source_id": "s"}, {"source_id": "m"}],
        sources,
    )
    assert shown == "(Midgley, 1994; Smith, 1994; UNCHS, 1996; Gandelsonas, 2002)"


def test_same_author_and_year_are_lettered_in_the_list_and_the_text() -> None:
    apples = {"source_id": "apples", "author": "Ada Smith", "year": "2018", "title": "Apples"}
    bananas = {"source_id": "bananas", "author": "Ada Smith", "year": "2018", "title": "Bananas"}
    other = {"source_id": "other", "author": "Bea Jones", "year": "2018", "title": "Other"}
    sources = [bananas, other, apples]
    cited = ["bananas", "other", "apples"]
    assert _ref_lines(cited, sources) == [
        _ref_line({**other, "year": "2018"}),
        _ref_line({**apples, "year": "2018a"}),
        _ref_line({**bananas, "year": "2018b"}),
    ]
    assert _cite([{"source_id": "apples"}], sources, cited) == "(Smith, 2018a)"
    assert _cite([{"source_id": "bananas", "page": "4"}], sources, cited) == "(Smith, 2018b, p. 4)"
    assert _cite([{"source_id": "other"}], sources, cited) == "(Jones, 2018)"


def test_a_partial_citation_letters_the_cited_works_on_both_sides() -> None:
    first = {"source_id": "first", "author": "Ada Smith", "year": "2018", "title": "Apples"}
    second = {"source_id": "second", "author": "Ada Smith", "year": "2018", "title": "Bananas"}
    third = {"source_id": "third", "author": "Ada Smith", "year": "2018", "title": "Cherries"}
    sources = [first, second, third]
    cited = ["second", "third"]
    assert _cite([{"source_id": "second"}, {"source_id": "third"}], sources) == (
        "(Smith, 2018a; Smith, 2018b)"
    )
    assert _cite([{"source_id": "second"}], sources, cited) == "(Smith, 2018a)"
    assert _cite([{"source_id": "third"}], sources, cited) == "(Smith, 2018b)"
    assert _ref_lines(cited, sources) == [
        _ref_line({**second, "year": "2018a"}),
        _ref_line({**third, "year": "2018b"}),
    ]


def test_a_missing_year_letter_uses_a_space() -> None:
    first = {"source_id": "first", "author": "Ada Smith", "title": "Apples"}
    second = {"source_id": "second", "author": "Ada Smith", "title": "Bananas"}
    sources = [first, second]
    assert _cite([{"source_id": "first"}, {"source_id": "second"}], sources) == (
        "(Smith, no date a; Smith, no date b)"
    )
    assert _ref_lines(["first", "second"], sources) == [
        _ref_line({**first, "year": "no date a"}),
        _ref_line({**second, "year": "no date b"}),
    ]


def test_an_inverted_personal_name_is_one_author() -> None:
    source = {"source_id": "ada", "author": "Smith, Ada", "year": "2018", "title": "Inverted"}
    assert _cite([{"source_id": "ada"}], [source]) == "(Smith, 2018)"


def test_a_particle_surname_is_one_author() -> None:
    source = {
        "source_id": "berg",
        "author": "van der Berg, Ann",
        "year": "2018",
        "title": "Particles",
    }
    assert _cite([{"source_id": "berg"}], [source]) == "(van der Berg, 2018)"


def test_a_given_name_before_the_family_name_stays_the_family_name() -> None:
    source = {"source_id": "ada", "author": "Ada Smith", "year": "2018", "title": "Given first"}
    assert _cite([{"source_id": "ada"}], [source]) == "(Smith, 2018)"


def test_initialled_names_stay_three_family_names() -> None:
    source = {
        "source_id": "initials",
        "author": "Schmidt, J.C., Yackulic, C.B. and Kuhn, E.",
        "year": "2023",
        "title": "Initials",
    }
    shown = _cite([{"source_id": "initials"}], [source])
    assert shown == "(Schmidt, Yackulic and Kuhn, 2023)"
    assert "et al." not in shown


def test_comma_separated_family_names_are_kept() -> None:
    three = {
        "source_id": "three",
        "author": "Smith, Jones and Brown",
        "year": "2018",
        "title": "Three family names",
    }
    four = {
        "source_id": "four",
        "author": "Smith, Jones, Brown and Davis",
        "year": "2018",
        "title": "Four family names",
    }
    assert _cite([{"source_id": "three"}], [three]) == "(Smith, Jones and Brown, 2018)"
    assert _cite([{"source_id": "four"}], [four]) == "(Smith et al., 2018)"


def test_comma_separated_family_names_without_and_keep_every_name() -> None:
    three = {
        "source_id": "three",
        "author": "Smith, Jones, Brown",
        "year": "2018",
        "title": "Three family names",
    }
    initials = {
        "source_id": "initials",
        "author": "Jones, J.C., Smith",
        "year": "2018",
        "title": "Inverted initials then surname",
    }
    assert _cite([{"source_id": "three"}], [three]) == "(Smith, Jones and Brown, 2018)"
    assert _cite([{"source_id": "initials"}], [initials]) == "(Jones and Smith, 2018)"


def test_a_capitalised_van_stays_a_given_name() -> None:
    morrison = {
        "source_id": "morrison",
        "author": "Van Morrison",
        "year": "2018",
        "title": "Morrison",
    }
    jones = {"source_id": "jones", "author": "Van Jones", "year": "2018", "title": "Jones"}
    assert _cite([{"source_id": "morrison"}], [morrison]) == "(Morrison, 2018)"
    assert _cite([{"source_id": "jones"}], [jones]) == "(Jones, 2018)"


def test_two_inverted_authors_stay_two_authors() -> None:
    smith = {
        "source_id": "smith",
        "author": "Smith, Ada and Jones, Bea",
        "year": "2018",
        "title": "Two inverted authors",
    }
    berg = {
        "source_id": "berg",
        "author": "van der Berg, Ann and Smith, Ada",
        "year": "2018",
        "title": "Particle and inverted",
    }
    assert _cite([{"source_id": "smith"}], [smith]) == "(Smith and Jones, 2018)"
    assert _cite([{"source_id": "berg"}], [berg]) == "(van der Berg and Smith, 2018)"


def test_an_initials_only_name_stays_in_the_citation() -> None:
    alone = {"source_id": "initials", "author": "J.C.", "year": "2018", "title": "Initials"}
    spaced = {"source_id": "spaced", "author": "J. C.", "year": "2018", "title": "Spaced"}
    assert _cite([{"source_id": "initials"}], [alone]) == "(J.C., 2018)"
    assert _cite([{"source_id": "spaced"}], [spaced]) == "(J. C., 2018)"


def test_an_initials_only_coauthor_stays_in_the_citation() -> None:
    second = {
        "source_id": "pair",
        "author": "Smith and J.C.",
        "year": "2018",
        "title": "Initials second",
    }
    first = {
        "source_id": "first",
        "author": "J.C. and Smith",
        "year": "2018",
        "title": "Initials first",
    }
    middle = {
        "source_id": "middle",
        "author": "Smith and J.C. and Jones",
        "year": "2018",
        "title": "Initials in the middle",
    }
    both = {
        "source_id": "both",
        "author": "J.C. and A.B.",
        "year": "2018",
        "title": "Two initials",
    }
    spaced = {
        "source_id": "spaced",
        "author": "Smith and J. C.",
        "year": "2018",
        "title": "Spaced initials",
    }
    expected = "(Smith and J.C., 2018)"
    assert _cite([{"source_id": "pair"}], [second]) == expected
    assert _cite([{"source_id": "first"}], [first]) == "(J.C. and Smith, 2018)"
    assert _cite([{"source_id": "middle"}], [middle]) == "(Smith, J.C. and Jones, 2018)"
    assert _cite([{"source_id": "both"}], [both]) == "(J.C. and A.B., 2018)"
    assert _cite([{"source_id": "spaced"}], [spaced]) == "(Smith and J. C., 2018)"


def test_inverted_authors_in_a_comma_list_stay_authors() -> None:
    two = {
        "source_id": "two",
        "author": "Smith, Ada, Jones, Bea",
        "year": "2018",
        "title": "Two inverted authors",
    }
    three = {
        "source_id": "three",
        "author": "Smith, Ada, Jones, Bea, Brown, Bob",
        "year": "2018",
        "title": "Three inverted authors",
    }
    particles = {
        "source_id": "particles",
        "author": "van der Berg, Ann, Smith, Ada",
        "year": "2018",
        "title": "Particle in a comma list",
    }
    capital = {
        "source_id": "capital",
        "author": "Van der Berg, Ann, De la Cruz, Juan",
        "year": "2018",
        "title": "Capital particles in a comma list",
    }
    assert _cite([{"source_id": "two"}], [two]) == "(Smith and Jones, 2018)"
    assert _cite([{"source_id": "three"}], [three]) == "(Smith, Jones and Brown, 2018)"
    assert _cite([{"source_id": "particles"}], [particles]) == "(van der Berg and Smith, 2018)"
    assert _cite([{"source_id": "capital"}], [capital]) == "(Van der Berg and De la Cruz, 2018)"


def test_an_inverted_name_and_a_natural_name_stay_two_authors() -> None:
    source = {
        "source_id": "mixed",
        "author": "van der Berg, Ann and Ada Smith",
        "year": "2018",
        "title": "Mixed order",
    }
    assert _cite([{"source_id": "mixed"}], [source]) == "(van der Berg and Smith, 2018)"


def _forms(source: dict) -> tuple[str, str, str]:
    return _shown({"source_id": source["source_id"]}, [source])


def _shown(
    marker: dict[str, str],
    sources: list,
    cited: list[str] | None = None,
) -> tuple[str, str, str]:
    text = _cite([marker], sources, cited)
    return text, text, text


def test_comma_separated_family_names_without_and_reach_et_al() -> None:
    five = {
        "source_id": "five",
        "author": "Smith, Jones, Brown, Davis, Clark",
        "year": "2018",
        "title": "Five family names",
    }
    four_structured = {
        "source_id": "four",
        "authors": ["Smith", "Jones", "Brown", "Davis"],
        "year": "2018",
        "title": "Four family names",
    }
    three = {
        "source_id": "three",
        "author": "Smith, Jones, Brown",
        "year": "2018",
        "title": "Three family names",
    }
    assert _forms(four_structured) == ("(Smith et al., 2018)",) * 3
    assert _forms(five) == ("(Smith et al., 2018)",) * 3
    assert _forms(three) == ("(Smith, Jones and Brown, 2018)",) * 3
    assert "et al." not in _ref_lines(["four"], [four_structured])[0]
    assert "et al." not in _ref_lines(["five"], [five])[0]


def test_inverted_authors_use_a_delimiter_initials_or_structured_names() -> None:
    joined = {
        "source_id": "joined",
        "author": "Smith, Ada and Jones, Bea",
        "year": "2018",
        "title": "Joined",
    }
    ampersand = {
        "source_id": "ampersand",
        "author": "Smith, Ada & Jones, Bea",
        "year": "2018",
        "title": "Ampersand",
    }
    semicolon = {
        "source_id": "semicolon",
        "author": "Smith, Ada; Jones, Bea",
        "year": "2018",
        "title": "Semicolon",
    }
    three = {
        "source_id": "three",
        "author": "Smith, Ada, Brown, Cal and Jones, Bea",
        "year": "2018",
        "title": "Three inverted",
    }
    initials = {
        "source_id": "initials",
        "author": "Smith, A., Jones, B.",
        "year": "2018",
        "title": "Initials",
    }
    given = {
        "source_id": "given",
        "author": "Smith, A.",
        "year": "2018",
        "title": "One inverted",
    }
    natural = {
        "source_id": "natural",
        "author": "Ada Smith, Bea Jones",
        "year": "2018",
        "title": "Two natural names",
    }
    records = {
        "source_id": "records",
        "authors": [
            {"family": "Smith", "given": "Ada"},
            {"family": "Jones", "given": "Bea"},
        ],
        "year": "2018",
        "title": "Records",
    }
    strings = {
        "source_id": "strings",
        "authors": ["Smith, Ada", "Jones, Bea"],
        "year": "2018",
        "title": "Strings",
    }
    organisation = {
        "source_id": "organisation",
        "authors": [{"organisation": "United Nations"}],
        "year": "2018",
        "title": "Organisation",
    }
    assert _forms(joined) == ("(Smith and Jones, 2018)",) * 3
    assert _forms(ampersand) == ("(Smith and Jones, 2018)",) * 3
    assert _forms(semicolon) == ("(Smith and Jones, 2018)",) * 3
    assert _forms(three) == ("(Smith, Brown and Jones, 2018)",) * 3
    assert _forms(initials) == ("(Smith and Jones, 2018)",) * 3
    assert _forms(given) == ("(Smith, 2018)",) * 3
    assert _forms(natural) == ("(Smith and Jones, 2018)",) * 3
    assert _forms(records) == ("(Smith and Jones, 2018)",) * 3
    assert _forms(strings) == ("(Smith and Jones, 2018)",) * 3
    assert _forms(organisation) == ("(United Nations, 2018)",) * 3


def test_structured_entries_are_read_one_by_one() -> None:
    """Each structured entry is one author. Joining them and parsing again is not."""
    inverted_then_surname = {
        "source_id": "strings",
        "authors": ["Smith, Ada", "Jones"],
        "year": "2018",
        "title": "Strings",
    }
    initials_then_surname = {
        "source_id": "initialled",
        "authors": ["Smith, A.", "Jones"],
        "year": "2018",
        "title": "Initials then a surname",
    }
    inverted_then_natural = {
        "source_id": "natural",
        "authors": ["Smith, Ada", "Bea Jones"],
        "year": "2018",
        "title": "Inverted then natural",
    }
    initials_author = {
        "source_id": "initials",
        "authors": ["J.C.", "Smith"],
        "year": "2018",
        "title": "Initials",
    }
    family_then_surname = {
        "source_id": "records",
        "authors": [{"family": "Smith", "given": "Ada"}, {"family": "Jones"}],
        "year": "2018",
        "title": "Records",
    }
    family_then_organisation = {
        "source_id": "mixed",
        "authors": [
            {"family": "Smith", "given": "Ada"},
            {"organisation": "World Bank"},
        ],
        "year": "2018",
        "title": "Person and organisation",
    }
    four = {
        "source_id": "four",
        "authors": ["Smith", "Jones", "Brown", "Davis"],
        "year": "2018",
        "title": "Four names",
    }
    six = {
        "source_id": "six",
        "authors": ["Ng", "Ortiz", "Patel", "Quinn", "Rossi", "Silva"],
        "year": "2018",
        "title": "Six names",
    }
    joined = {
        "source_id": "joined",
        "author": "Smith, Ada and Jones",
        "year": "2018",
        "title": "Joined",
    }
    joined_initials = {
        "source_id": "joined-initials",
        "author": "Smith, A. and Jones",
        "year": "2018",
        "title": "Joined initials",
    }
    joined_natural = {
        "source_id": "joined-natural",
        "author": "Smith, Ada and Bea Jones",
        "year": "2018",
        "title": "Joined natural",
    }
    joined_organisation = {
        "source_id": "joined-organisation",
        "author": "Smith, Ada and World Bank",
        "year": "2018",
        "title": "Joined organisation",
    }
    assert _forms(inverted_then_surname) == ("(Smith and Jones, 2018)",) * 3
    assert _cite([{"source_id": "joined"}], [joined]) == "(Smith, Ada and Jones, 2018)"
    assert _forms(initials_then_surname) == ("(Smith and Jones, 2018)",) * 3
    assert _cite([{"source_id": "joined-initials"}], [joined_initials]) == (
        "(Smith and Jones, 2018)"
    )
    assert _forms(inverted_then_natural) == ("(Smith and Jones, 2018)",) * 3
    assert _cite([{"source_id": "joined-natural"}], [joined_natural]) == ("(Smith and Jones, 2018)")
    assert _forms(initials_author) == ("(J.C. and Smith, 2018)",) * 3
    assert _forms(family_then_surname) == ("(Smith and Jones, 2018)",) * 3
    assert _forms(family_then_organisation) == ("(Smith and World Bank, 2018)",) * 3
    assert _cite([{"source_id": "joined-organisation"}], [joined_organisation]) == (
        "(Smith and World Bank, 2018)"
    )
    assert _forms(four) == ("(Smith et al., 2018)",) * 3
    assert _forms(six) == ("(Ng et al., 2018)",) * 3


def test_structured_authors_letter_and_list_like_an_author_string() -> None:
    apples = {
        "source_id": "apples",
        "authors": [{"family": "Smith", "given": "Ada"}],
        "year": "2018",
        "title": "Apples",
    }
    bananas = {
        "source_id": "bananas",
        "authors": [{"family": "Smith", "given": "Ada"}],
        "year": "2018",
        "title": "Bananas",
    }
    sources = [bananas, apples]
    cited = ["apples", "bananas"]
    assert _shown({"source_id": "apples"}, sources, cited) == ("(Smith, 2018a)",) * 3
    assert _shown({"source_id": "bananas"}, sources, cited) == ("(Smith, 2018b)",) * 3
    assert _ref_lines(cited, sources) == [
        _ref_line({"author": "Smith, A.", "year": "2018a", "title": "Apples"}),
        _ref_line({"author": "Smith, A.", "year": "2018b", "title": "Bananas"}),
    ]
    string_work = {
        "source_id": "bananas",
        "author": "Ada Smith",
        "year": "2018",
        "title": "Bananas",
    }
    mixed = [apples, string_work]
    assert _shown({"source_id": "bananas"}, mixed, cited) == ("(Smith, 2018b)",) * 3
    assert _shown({"source_id": "apples"}, sources) == ("(Smith, 2018)",) * 3
    one = ["apples"]
    assert _shown({"source_id": "apples"}, sources, one) == ("(Smith, 2018)",) * 3
    assert _ref_lines(one, sources) == [
        _ref_line({"author": "Smith, A.", "year": "2018", "title": "Apples"})
    ]
    pair = {
        "source_id": "pair",
        "authors": [
            {"family": "Smith", "given": "Ada"},
            {"family": "Jones", "given": "Bea"},
        ],
        "year": "2018",
        "title": "Pair",
    }
    assert _cite([{"source_id": "pair"}], [pair]) == "(Smith and Jones, 2018)"
    assert _ref_lines(["pair"], [pair]) == [
        _ref_line({"author": "Smith, A. and Jones, B.", "year": "2018", "title": "Pair"})
    ]


def test_a_structured_string_list_letters_and_keeps_each_entry() -> None:
    apples = {
        "source_id": "apples",
        "authors": ["Ada Smith"],
        "year": "2018",
        "title": "Apples",
    }
    bananas = {
        "source_id": "bananas",
        "authors": ["Ada Smith"],
        "year": "2018",
        "title": "Bananas",
    }
    cited = ["apples", "bananas"]
    sources = [bananas, apples]
    assert _shown({"source_id": "bananas"}, sources, cited) == ("(Smith, 2018b)",) * 3
    assert _ref_lines(cited, sources) == [
        _ref_line({"author": "Ada Smith", "year": "2018a", "title": "Apples"}),
        _ref_line({"author": "Ada Smith", "year": "2018b", "title": "Bananas"}),
    ]
    inverted = [
        {
            "source_id": "apples",
            "authors": ["Smith, Ada"],
            "year": "2018",
            "title": "Apples",
        },
        {
            "source_id": "bananas",
            "authors": ["Smith, Ada"],
            "year": "2018",
            "title": "Bananas",
        },
    ]
    assert _shown({"source_id": "apples"}, inverted, cited) == ("(Smith, 2018a)",) * 3
    assert _ref_lines(cited, inverted) == [
        _ref_line({"author": "Smith, Ada", "year": "2018a", "title": "Apples"}),
        _ref_line({"author": "Smith, Ada", "year": "2018b", "title": "Bananas"}),
    ]


def test_a_structured_organisation_letters_like_its_name() -> None:
    apples = {
        "source_id": "apples",
        "authors": [{"organisation": "United Nations"}],
        "year": "2018",
        "title": "Apples",
    }
    bananas = {
        "source_id": "bananas",
        "authors": [{"organisation": "United Nations"}],
        "year": "2018",
        "title": "Bananas",
    }
    sources = [bananas, apples]
    cited = ["apples", "bananas"]
    assert _shown({"source_id": "bananas"}, sources, cited) == ("(United Nations, 2018b)",) * 3
    assert _ref_lines(cited, sources) == [
        _ref_line({"author": "United Nations", "year": "2018a", "title": "Apples"}),
        _ref_line({"author": "United Nations", "year": "2018b", "title": "Bananas"}),
    ]


def test_a_structured_particle_name_lists_like_the_author_string() -> None:
    source = {
        "source_id": "berg",
        "authors": [{"family": "van der Berg", "given": "Ann"}],
        "year": "2018",
        "title": "Particles",
    }
    assert _cite([{"source_id": "berg"}], [source]) == "(van der Berg, 2018)"
    assert _ref_lines(["berg"], [source]) == [
        _ref_line({"author": "van der Berg, A.", "year": "2018", "title": "Particles"})
    ]


def test_structured_authors_with_no_year_use_a_spaced_letter() -> None:
    first = {
        "source_id": "first",
        "authors": [{"family": "Smith", "given": "Ada"}],
        "title": "Apples",
    }
    second = {
        "source_id": "second",
        "authors": [{"family": "Smith", "given": "Ada"}],
        "title": "Bananas",
    }
    sources = [first, second]
    assert _cite([{"source_id": "first"}, {"source_id": "second"}], sources) == (
        "(Smith, no date a; Smith, no date b)"
    )
    assert _ref_lines(["first", "second"], sources) == [
        _ref_line({"author": "Smith, A.", "year": "no date a", "title": "Apples"}),
        _ref_line({"author": "Smith, A.", "year": "no date b", "title": "Bananas"}),
    ]


def test_different_given_names_do_not_share_a_year_letter() -> None:
    ada = {
        "source_id": "ada",
        "authors": [{"family": "Smith", "given": "Ada"}],
        "year": "2018",
        "title": "Apples",
    }
    bea = {
        "source_id": "bea",
        "authors": [{"family": "Smith", "given": "Bea"}],
        "year": "2018",
        "title": "Bananas",
    }
    sources = [ada, bea]
    assert _cite([{"source_id": "ada"}, {"source_id": "bea"}], sources) == (
        "(A. Smith, 2018; B. Smith, 2018)"
    )


def test_a_structured_list_overrides_a_disagreeing_author_string() -> None:
    apples = {
        "source_id": "apples",
        "author": "Ada Smith",
        "authors": [{"family": "Jones", "given": "Bea"}],
        "year": "2018",
        "title": "Apples",
    }
    bananas = {
        "source_id": "bananas",
        "author": "Ada Smith",
        "authors": [{"family": "Jones", "given": "Bea"}],
        "year": "2018",
        "title": "Bananas",
    }
    sources = [bananas, apples]
    cited = ["apples", "bananas"]
    assert _shown({"source_id": "apples"}, sources, cited) == ("(Jones, 2018a)",) * 3
    assert _shown({"source_id": "bananas"}, sources, cited) == ("(Jones, 2018b)",) * 3
    assert _ref_lines(cited, sources) == [
        _ref_line({"author": "Jones, B.", "year": "2018a", "title": "Apples"}),
        _ref_line({"author": "Jones, B.", "year": "2018b", "title": "Bananas"}),
    ]
    assert _shown({"source_id": "apples"}, sources) == ("(Jones, 2018)",) * 3
    assert _shown({"source_id": "apples"}, sources, ["apples"]) == ("(Jones, 2018)",) * 3
    assert _ref_lines(["apples"], sources) == [
        _ref_line({"author": "Jones, B.", "year": "2018", "title": "Apples"})
    ]


def test_different_structured_names_do_not_share_an_author_string_letter() -> None:
    other = {
        "source_id": "other",
        "author": "Ada Smith",
        "authors": [{"family": "Other", "given": "Otto"}],
        "year": "2018",
        "title": "Apples",
    }
    smith = {
        "source_id": "smith",
        "author": "Ada Smith",
        "authors": [{"family": "Smith", "given": "Ada"}],
        "year": "2018",
        "title": "Bananas",
    }
    sources = [smith, other]
    cited = ["other", "smith"]
    assert _cite([{"source_id": "other"}, {"source_id": "smith"}], sources, cited) == (
        "(Other, 2018; Smith, 2018)"
    )
    assert _shown({"source_id": "other"}, sources, cited) == ("(Other, 2018)",) * 3
    assert _shown({"source_id": "smith"}, sources, cited) == ("(Smith, 2018)",) * 3
    assert _ref_lines(cited, sources) == [
        _ref_line({"author": "Other, O.", "year": "2018", "title": "Apples"}),
        _ref_line({"author": "Smith, A.", "year": "2018", "title": "Bananas"}),
    ]


def test_the_same_structured_name_letters_when_author_strings_differ() -> None:
    apples = {
        "source_id": "apples",
        "author": "Ada Smith",
        "authors": [{"family": "Jones", "given": "Bea"}],
        "year": "2018",
        "title": "Apples",
    }
    bananas = {
        "source_id": "bananas",
        "author": "Someone Else",
        "authors": [{"family": "Jones", "given": "Bea"}],
        "year": "2018",
        "title": "Bananas",
    }
    sources = [bananas, apples]
    cited = ["apples", "bananas"]
    assert _shown({"source_id": "bananas"}, sources, cited) == ("(Jones, 2018b)",) * 3
    assert _ref_lines(cited, sources) == [
        _ref_line({"author": "Jones, B.", "year": "2018a", "title": "Apples"}),
        _ref_line({"author": "Jones, B.", "year": "2018b", "title": "Bananas"}),
    ]


def test_a_structured_string_overrides_a_disagreeing_author_string() -> None:
    apples = {
        "source_id": "apples",
        "author": "Ada Smith",
        "authors": ["Jones, Bea"],
        "year": "2018",
        "title": "Apples",
    }
    bananas = {
        "source_id": "bananas",
        "author": "Someone Else",
        "authors": ["Jones, Bea"],
        "year": "2018",
        "title": "Bananas",
    }
    sources = [bananas, apples]
    cited = ["apples", "bananas"]
    assert _shown({"source_id": "apples"}, sources, cited) == ("(Jones, 2018a)",) * 3
    assert _ref_lines(cited, sources) == [
        _ref_line({"author": "Jones, Bea", "year": "2018a", "title": "Apples"}),
        _ref_line({"author": "Jones, Bea", "year": "2018b", "title": "Bananas"}),
    ]


def test_four_structured_names_override_an_author_string() -> None:
    source = {
        "source_id": "four",
        "author": "Ada Smith",
        "authors": ["Ng", "Ortiz", "Patel", "Quinn"],
        "year": "2018",
        "title": "Four names",
    }
    assert _forms(source) == ("(Ng et al., 2018)",) * 3
    assert _ref_lines(["four"], [source]) == [
        _ref_line(
            {
                "author": "Ng, Ortiz, Patel and Quinn",
                "year": "2018",
                "title": "Four names",
            }
        )
    ]


def test_an_initials_list_overrides_an_author_string() -> None:
    source = {
        "source_id": "initials",
        "author": "Ada Smith",
        "authors": ["J.C."],
        "year": "2018",
        "title": "Initials",
    }
    assert _forms(source) == ("(J.C., 2018)",) * 3
    assert _ref_lines(["initials"], [source]) == [
        _ref_line({"author": "J.C.", "year": "2018", "title": "Initials"})
    ]


def test_a_structured_organisation_overrides_a_disagreeing_author_string() -> None:
    apples = {
        "source_id": "apples",
        "author": "Ada Smith",
        "authors": [{"organisation": "United Nations"}],
        "year": "2018",
        "title": "Apples",
    }
    bananas = {
        "source_id": "bananas",
        "author": "Bea Jones",
        "authors": [{"organisation": "United Nations"}],
        "year": "2018",
        "title": "Bananas",
    }
    sources = [bananas, apples]
    cited = ["apples", "bananas"]
    assert _shown({"source_id": "bananas"}, sources, cited) == ("(United Nations, 2018b)",) * 3
    assert _ref_lines(cited, sources) == [
        _ref_line({"author": "United Nations", "year": "2018a", "title": "Apples"}),
        _ref_line({"author": "United Nations", "year": "2018b", "title": "Bananas"}),
    ]
    assert _shown({"source_id": "apples"}, sources) == ("(United Nations, 2018)",) * 3


def test_a_work_organisation_does_not_override_a_structured_list() -> None:
    apples = {
        "source_id": "apples",
        "organisation": True,
        "author": "United Nations",
        "authors": [{"family": "Jones", "given": "Bea"}],
        "year": "2018",
        "title": "Apples",
    }
    bananas = {
        "source_id": "bananas",
        "organisation": True,
        "author": "World Bank",
        "authors": [{"family": "Jones", "given": "Bea"}],
        "year": "2018",
        "title": "Bananas",
    }
    sources = [bananas, apples]
    cited = ["apples", "bananas"]
    assert _shown({"source_id": "apples"}, sources, cited) == ("(Jones, 2018a)",) * 3
    assert _ref_lines(cited, sources) == [
        _ref_line({"author": "Jones, B.", "year": "2018a", "title": "Apples"}),
        _ref_line({"author": "Jones, B.", "year": "2018b", "title": "Bananas"}),
    ]


def test_an_empty_authors_list_falls_back_to_the_author_string() -> None:
    apples = {
        "source_id": "apples",
        "author": "Ada Smith",
        "authors": [],
        "year": "2018",
        "title": "Apples",
    }
    bananas = {
        "source_id": "bananas",
        "author": "Ada Smith",
        "authors": [],
        "year": "2018",
        "title": "Bananas",
    }
    sources = [bananas, apples]
    cited = ["apples", "bananas"]
    assert _shown({"source_id": "bananas"}, sources, cited) == ("(Smith, 2018b)",) * 3
    assert _ref_lines(cited, sources) == [
        _ref_line({"author": "Ada Smith", "year": "2018a", "title": "Apples"}),
        _ref_line({"author": "Ada Smith", "year": "2018b", "title": "Bananas"}),
    ]


def test_agreeing_author_fields_match_either_field_alone() -> None:
    both = {
        "source_id": "both",
        "author": "Ada Smith",
        "authors": [{"family": "Smith", "given": "Ada"}],
        "year": "2018",
        "title": "Apples",
    }
    string_only = {
        "source_id": "string",
        "author": "Smith, A.",
        "year": "2018",
        "title": "Apples",
    }
    list_only = {
        "source_id": "list",
        "authors": [{"family": "Smith", "given": "Ada"}],
        "year": "2018",
        "title": "Apples",
    }
    assert _forms(both) == _forms(string_only) == _forms(list_only) == ("(Smith, 2018)",) * 3
    assert _ref_lines(["both"], [both]) == [
        _ref_line({"author": "Smith, A.", "year": "2018", "title": "Apples"})
    ]
    assert _ref_lines(["both"], [both]) == _ref_lines(["string"], [string_only])
    assert _ref_lines(["both"], [both]) == _ref_lines(["list"], [list_only])


def test_a_work_organisation_with_an_empty_authors_list_keeps_its_name() -> None:
    source = {
        "source_id": "org",
        "organisation": True,
        "author": "United Nations",
        "authors": [],
        "year": "2018",
        "title": "Report",
    }
    assert _forms(source) == ("(United Nations, 2018)",) * 3
    assert _ref_lines(["org"], [source]) == [
        _ref_line({"author": "United Nations", "year": "2018", "title": "Report"})
    ]


def test_the_same_organisation_letters_across_a_flag_and_a_structured_list() -> None:
    listed = {
        "source_id": "listed",
        "organisation": True,
        "author": "United Nations",
        "authors": [{"organisation": "United Nations"}],
        "year": "2018",
        "title": "Apples",
    }
    flagged = {
        "source_id": "flagged",
        "organisation": True,
        "author": "United Nations",
        "year": "2018",
        "title": "Bananas",
    }
    sources = [flagged, listed]
    cited = ["listed", "flagged"]
    assert _shown({"source_id": "listed"}, sources, cited) == ("(United Nations, 2018a)",) * 3
    assert _shown({"source_id": "flagged"}, sources, cited) == ("(United Nations, 2018b)",) * 3
    assert (
        _cite([{"source_id": "listed"}, {"source_id": "flagged"}], sources)
        == "(United Nations, 2018a; United Nations, 2018b)"
    )
    assert _shown({"source_id": "listed"}, sources) == ("(United Nations, 2018)",) * 3
    assert _ref_lines(cited, sources) == [
        _ref_line({"author": "United Nations", "year": "2018a", "title": "Apples"}),
        _ref_line({"author": "United Nations", "year": "2018b", "title": "Bananas"}),
    ]


def test_a_structured_organisation_letters_with_a_flagged_author_string() -> None:
    listed = {
        "source_id": "listed",
        "authors": [{"organisation": "United Nations"}],
        "year": "2018",
        "title": "Apples",
    }
    flagged = {
        "source_id": "flagged",
        "organisation": True,
        "author": "United Nations",
        "year": "2018",
        "title": "Bananas",
    }
    sources = [flagged, listed]
    cited = ["listed", "flagged"]
    assert _shown({"source_id": "flagged"}, sources, cited) == ("(United Nations, 2018b)",) * 3
    assert _ref_lines(cited, sources) == [
        _ref_line({"author": "United Nations", "year": "2018a", "title": "Apples"}),
        _ref_line({"author": "United Nations", "year": "2018b", "title": "Bananas"}),
    ]
    assert _shown({"source_id": "flagged"}, sources, ["flagged"]) == ("(United Nations, 2018)",) * 3


def test_an_agreeing_organisation_record_letters_with_a_flagged_string() -> None:
    listed = {
        "source_id": "listed",
        "organisation": True,
        "author": "united nations",
        "authors": [{"organisation": "United Nations"}],
        "year": "2018",
        "title": "Apples",
    }
    flagged = {
        "source_id": "flagged",
        "organisation": True,
        "author": "United Nations",
        "year": "2018",
        "title": "Bananas",
    }
    sources = [flagged, listed]
    cited = ["listed", "flagged"]
    assert _shown({"source_id": "listed"}, sources, cited) == ("(United Nations, 2018a)",) * 3
    assert _ref_lines(cited, sources) == [
        _ref_line({"author": "United Nations", "year": "2018a", "title": "Apples"}),
        _ref_line({"author": "United Nations", "year": "2018b", "title": "Bananas"}),
    ]


def test_an_empty_organisation_list_letters_with_a_structured_organisation() -> None:
    empty = {
        "source_id": "empty",
        "organisation": True,
        "author": "United Nations",
        "authors": [],
        "year": "2018",
        "title": "Apples",
    }
    listed = {
        "source_id": "listed",
        "authors": [{"organisation": "United Nations"}],
        "year": "2018",
        "title": "Bananas",
    }
    sources = [listed, empty]
    cited = ["empty", "listed"]
    assert _shown({"source_id": "listed"}, sources, cited) == ("(United Nations, 2018b)",) * 3
    assert _ref_lines(cited, sources) == [
        _ref_line({"author": "United Nations", "year": "2018a", "title": "Apples"}),
        _ref_line({"author": "United Nations", "year": "2018b", "title": "Bananas"}),
    ]


def test_two_organisation_names_letter_with_the_joined_author_string() -> None:
    listed = {
        "source_id": "listed",
        "authors": [
            {"organisation": "United Nations"},
            {"organisation": "World Bank"},
        ],
        "year": "2018",
        "title": "Apples",
    }
    flagged = {
        "source_id": "flagged",
        "organisation": True,
        "author": "United Nations and World Bank",
        "year": "2018",
        "title": "Bananas",
    }
    sources = [flagged, listed]
    cited = ["listed", "flagged"]
    expected = "(United Nations and World Bank, 2018b)"
    assert _shown({"source_id": "flagged"}, sources, cited) == (expected,) * 3
    assert _ref_lines(cited, sources) == [
        _ref_line({"author": "United Nations and World Bank", "year": "2018a", "title": "Apples"}),
        _ref_line({"author": "United Nations and World Bank", "year": "2018b", "title": "Bananas"}),
    ]


def test_different_organisations_do_not_share_a_letter() -> None:
    listed = {
        "source_id": "listed",
        "authors": [{"organisation": "United Nations"}],
        "year": "2018",
        "title": "Apples",
    }
    flagged = {
        "source_id": "flagged",
        "organisation": True,
        "author": "World Bank",
        "year": "2018",
        "title": "Bananas",
    }
    sources = [flagged, listed]
    cited = ["listed", "flagged"]
    assert _cite([{"source_id": "listed"}, {"source_id": "flagged"}], sources, cited) == (
        "(United Nations, 2018; World Bank, 2018)"
    )
    assert _ref_lines(cited, sources) == [
        _ref_line({"author": "United Nations", "year": "2018", "title": "Apples"}),
        _ref_line({"author": "World Bank", "year": "2018", "title": "Bananas"}),
    ]


def test_a_structured_person_does_not_share_an_organisation_letter() -> None:
    person = {
        "source_id": "person",
        "organisation": True,
        "author": "United Nations",
        "authors": [{"family": "Jones", "given": "Bea"}],
        "year": "2018",
        "title": "Apples",
    }
    flagged = {
        "source_id": "flagged",
        "organisation": True,
        "author": "United Nations",
        "year": "2018",
        "title": "Bananas",
    }
    sources = [flagged, person]
    cited = ["person", "flagged"]
    assert _cite([{"source_id": "person"}, {"source_id": "flagged"}], sources, cited) == (
        "(Jones, 2018; United Nations, 2018)"
    )
    assert _shown({"source_id": "person"}, sources, cited) == ("(Jones, 2018)",) * 3
    assert _ref_lines(cited, sources) == [
        _ref_line({"author": "Jones, B.", "year": "2018", "title": "Apples"}),
        _ref_line({"author": "United Nations", "year": "2018", "title": "Bananas"}),
    ]


def test_a_capitalised_particle_stays_on_an_inverted_surname() -> None:
    berg = {
        "source_id": "berg",
        "author": "Van der Berg, Ann",
        "year": "2018",
        "title": "Capital particle",
    }
    cruz = {
        "source_id": "cruz",
        "author": "De la Cruz, Juan",
        "year": "2018",
        "title": "Two particles",
    }
    gogh = {
        "source_id": "gogh",
        "author": "Van Gogh, Vincent",
        "year": "2018",
        "title": "One particle",
    }
    assert _cite([{"source_id": "berg"}], [berg]) == "(Van der Berg, 2018)"
    assert _cite([{"source_id": "cruz"}], [cruz]) == "(De la Cruz, 2018)"
    assert _cite([{"source_id": "gogh"}], [gogh]) == "(Van Gogh, 2018)"


def test_labels_are_read_from_the_style_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CAMP_CITE_CTR_BACKEND", "python")
    style = load_style()
    style["page_single"] = "pg"
    style["et_al_from"] = 3
    style["missing_year"] = "n.d."
    three = {
        "source_id": "three",
        "author": "Ann Alpha and Bea Beta and Cal Gamma",
        "year": "2020",
        "title": "Three",
    }
    undated = {"source_id": "undated", "author": "Khan", "title": "Undated"}
    assert (
        harvard_cite([three, undated], [{"source_id": "three", "page": "2"}], style=style)
        == "(Alpha et al., 2020, pg 2)"
    )
    assert harvard_cite([three, undated], [{"source_id": "undated"}], style=style) == "(Khan, n.d.)"


def test_recorded_sources_render_in_list_order() -> None:
    from essay_writer.citations.camp_cite_adapter import format_reference_for_style

    ok_entries = _entries("okavango-brief-v1", "PHIL5001HK")
    ok_rendered = [_ref_lines([entry["source_id"]], [entry])[0] for entry in ok_entries]
    assert ok_rendered == [
        "International human right to water and environmental protection concerning the Senegal River (no date) Available at: https://lup.lub.lu.se/student-papers/record/5470213/file/5474189.pdf",
        "Analysis on management policies on water quantity conflict in transboundary rivers embedded with virtual water—Using ili river as the case (no date) Available at: https://doi.org/10.3390/su14159406",
        "Database of surface water diversion sites and daily withdrawals for the Upper Colorado River Basin, 1980–2022 (no date) Available at: https://doi.org/10.1038/s41597-024-04123-0",
        "Institutional levels of water management in the Colorado River basin region: A macro-historical geographic review (no date) Available at: https://doi.org/10.3389/frwa.2022.1024055",
        "The disappearing colorado river: historic and modern attempts to manage the lifeline of the United States southwest (no date) Available at: https://doi.org/10.4236/ojss.2021.1111027",
        "A strategic environmental water rights market for Colorado River reallocation (no date) Available at: https://doi.org/10.1038/s41893-025-01585-x",
        "If Rivers Have Rights, do Fish Have Rights Too? Examining the Relationship Between Rights of Nature and Animal Rights (no date) Available at: https://doi.org/10.58590/leoh.2026.005",
        "Biocultural ethics for human–river–biosphere co-inhabitation (no date) Available at: https://doi.org/10.3390/philosophies11040123",
        "The allocation of riparian water rights (no date) Available at: https://doi.org/10.1007/s10640-025-01044-3",
        "Community perceptions of environmental water: a review (no date) Available at: https://doi.org/10.1017/s0376892923000036",
        "Tradeoffs between water uses and environmental flows: a hydroeconomic analysis in the ebro basin (no date) Available at: https://doi.org/10.1007/s11269-019-02254-3",
        "Water allocation using the bankruptcy model: a case study of the missouri river (no date) Available at: https://doi.org/10.3390/w12030619",
    ]
    assert ok_rendered == [
        format_reference_for_style(entry, referencing_style="harvard_ctr")[0]
        for entry in ok_entries
    ]

    synth_entries = _entries("synth-mark-brief-v1", "SYN6004AA")
    synth_rendered = [_ref_lines([entry["source_id"]], [entry])[0] for entry in synth_entries]
    assert synth_rendered == [
        "Saeed, M.A. and Kersten, W. (2019) Drivers of sustainable supply chain management: identification and classification. Available at: https://doi.org/10.3390/su11041137",
        "Siems, E., Seuring, S.A. and Schilling, L. (2022) Stakeholder roles in sustainable supply chain management: a literature review. Available at: https://doi.org/10.1007/s11573-022-01117-5",
        "Türkay, M., Saraçoğlu, Ö. and Arslan, M.C. (2016) Sustainability in supply chain management: aggregate planning from sustainability perspective. Available at: https://doi.org/10.1371/journal.pone.0147502",
        "Mukhsin, M. and Suryanto, T. (2022) The effect of sustainable supply chain management on company performance mediated by competitive advantage. Available at: https://doi.org/10.3390/su14020818",
        "Karcıoğlu, R. and Öztürk, S. (2022) Sustainable cost management in the supply chain: A case analysis. Available at: https://doi.org/10.55094/hoec.1.1.05",
        "Ivanov, D. (2020) Viable supply chain model: integrating agility, resilience and sustainability perspectives—Lessons from and thinking beyond the COVID-19 pandemic. Available at: https://doi.org/10.1007/s10479-020-03640-6",
        "Ruiz‐Benítez, R. and López, C. (2026) Supply chain strategies adoption for sustainability under budgetary pressure. Available at: https://doi.org/10.1007/s12063-026-00596-x",
    ]


def test_recorded_in_text_uses_family_names_in_list_order() -> None:
    entries = _entries("synth-mark-brief-v1", "SYN6004AA")
    expected = [
        "(Saeed and Kersten, 2019)",
        "(Siems, Seuring and Schilling, 2022)",
        "(Türkay, Saraçoğlu and Arslan, 2016)",
        "(Mukhsin and Suryanto, 2022)",
        "(Karcıoğlu and Öztürk, 2022)",
        "(Ivanov, 2020)",
        "(Ruiz‐Benítez and López, 2026)",
    ]
    shown = [_cite([{"source_id": entry["source_id"]}], entries) for entry in entries]
    assert shown == expected


def test_synth_reference_list_is_alphabetical() -> None:
    entries = _entries("synth-mark-brief-v1", "SYN6004AA")
    lines = _ref_lines([entry["source_id"] for entry in entries], entries)
    titles = [
        "Viable supply chain model: integrating agility, resilience and sustainability perspectives—lessons from and thinking beyond the COVID-19 pandemic",
        "Sustainable cost management in the supply chain: A case analysis",
        "The Effect of Sustainable Supply Chain Management on Company Performance Mediated by Competitive Advantage",
        "Supply chain strategies adoption for sustainability under budgetary pressure",
        "Drivers of Sustainable Supply Chain Management: Identification and Classification",
        "Stakeholder roles in sustainable supply chain management: a literature review",
        "Sustainability in Supply Chain Management: Aggregate Planning from Sustainability Perspective",
    ]
    indexes = [
        next(index for index, line in enumerate(lines) if title.casefold() in line.casefold())
        for title in titles
    ]
    assert indexes == list(range(len(titles)))
    assert all("2022a" not in line for line in lines)


def test_okavango_reference_list_sorts_untitled_authors_by_title() -> None:
    def _sort_title(title: str) -> str:
        low = title.casefold()
        for prefix in ("the ", "an ", "a "):
            if low.startswith(prefix):
                return low[len(prefix) :]
        return low

    entries = _entries("okavango-brief-v1", "PHIL5001HK")
    lines = _ref_lines([entry["source_id"] for entry in entries], entries)
    order = sorted((entry["title"] for entry in entries), key=_sort_title)
    indexes = [
        next(index for index, line in enumerate(lines) if title.casefold() in line.casefold())
        for title in order
    ]
    assert indexes == list(range(len(order)))
    assert all(
        line.casefold().startswith(f"{title.casefold()} (no date)")
        for title, line in zip(order, lines, strict=True)
    )


def test_lookup_works_render_in_fixture_order() -> None:
    expected = {
        "lookup-official-fields-v1": [
            "Lovelace, A. (2019) Open lane under a named limit. Available at: https://doi.org/10.1000/oa-full",
            "A note with no address (2020)",
            "Jackson, M. (2018) A work with a file and no open page. Available at: https://doi.org/10.1000/oa-notitle",
            "Hopper, G. (2021) 'Consensus lane with a journal line', Journal of Lanes, 4, pp. 12\u201318. Available at: https://doi.org/10.1000/cs-full",
            "Consensus paper with a title only (no date)",
        ],
        "lookup-abstract-paywall-v1": [
            "Lovelace, A. (2019) Corridor capacity under a named constraint. Available at: https://doi.org/10.1000/kept-oa",
            "A note with no name (2020)",
            "Hopper, G. (2021) Consensus paper kept from the look-up. Available at: https://doi.org/10.1000/kept-cs",
            "Consensus paper with a title only (no date)",
        ],
    }
    from essay_writer.citations.camp_cite_adapter import format_reference_for_style

    for path in LOOKUPS:
        sources = _lookup_sources(path)
        rendered = [_ref_lines([source["source_id"]], [source])[0] for source in sources]
        assert rendered == expected[path.stem]
        assert rendered == [
            format_reference_for_style(source, referencing_style="harvard_ctr")[0]
            for source in sources
        ]


def test_recorded_same_author_same_year_list_is_lettered() -> None:
    for brief in ("okavango-brief-v1", "synth-mark-brief-v1"):
        _before, sources, _body = _same_year_sources(brief)
        note = _note(brief, "same-year-change.txt")
        prepared: list[dict] = []
        for index, source in enumerate(sources):
            row = dict(source)
            if not row.get("source_id"):
                row["source_id"] = f"{brief}-{index}"
            prepared.append(row)
        ids = [str(row["source_id"]) for row in prepared]
        lines = _ref_lines(list(reversed(ids)), prepared)
        assert lines == _ref_lines(ids, prepared)
        paired = [row for row in prepared if row.get("author") == note["new"]]
        assert len(paired) == 2
        year = str(paired[0]["year"])
        ordered = sorted(paired, key=lambda row: str(row["title"]).casefold())
        indexes: list[int] = []
        texts: list[str] = []
        for letter, source in zip("ab", ordered, strict=True):
            matches = [line for line in lines if str(source["title"]).casefold() in line.casefold()]
            expected_single = _ref_lines([source["source_id"]], [source])[0].replace(
                f"({year})", f"({year}{letter})", 1
            )
            assert matches == [expected_single]
            indexes.append(lines.index(matches[0]))
            texts.append(_cite([{"source_id": source["source_id"]}], prepared, ids))
            assert texts[-1].endswith(f", {year}{letter})")
        assert indexes == sorted(indexes)
        assert texts[0][: texts[0].rfind(",")] == texts[1][: texts[1].rfind(",")]


def test_a_missing_source_and_an_unknown_form_are_refused() -> None:
    source = {"source_id": "one", "author": "Khan", "year": "2021", "title": "One"}
    try:
        _cite([{"source_id": "missing"}], [source])
    except ValueError as error:
        assert "not in the list" in str(error)
    else:
        raise AssertionError("missing source was accepted")
    try:
        _cite([{"source_id": "one", "form": "footnote"}], [source])
    except ValueError as error:
        assert "form" in str(error)
    else:
        raise AssertionError("unknown form was accepted")


@pytest.mark.contract
def test_camp_cite_adapter_and_harvard_ctr_import_hygiene() -> None:
    """camp_cite_adapter and camp_cite.styles.harvard_ctr stay retired of citations/harvard and never import heavy runtime layers."""
    assert not (ROOT / "src" / "essay_writer" / "citations" / "harvard").exists()
    adapter_path = ROOT / "src" / "essay_writer" / "citations" / "camp_cite_adapter.py"
    forbidden_always = (
        "docx",
        "essay_writer.citations.cite_open",
        "essay_writer.research.saved_sources",
        "essay_writer.citations.citation_limits",
        "essay_writer.workspace",
        "essay_writer.word",
    )
    tree = ast.parse(adapter_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        for name in names:
            for blocked in forbidden_always:
                assert name != blocked and not name.startswith(blocked + "."), (
                    f"{adapter_path.name} must not import {name}"
                )

    code = (
        "import sys\n"
        "import camp_cite.styles.harvard_ctr\n"
        "import essay_writer.citations.camp_cite_adapter\n"
        "bad = [\n"
        "    m for m in sys.modules\n"
        "    if m == 'docx' or m.startswith('docx.')\n"
        "    or m.startswith('essay_writer.citations.cite_open')\n"
        "    or m.startswith('essay_writer.research.saved_sources')\n"
        "    or m.startswith('essay_writer.citations.citation_limits')\n"
        "    or m.startswith('essay_writer.workspace')\n"
        "    or m.startswith('essay_writer.word')\n"
        "]\n"
        "assert not bad, bad\n"
    )
    env = dict(os.environ)
    paths = [str(ROOT / "src")]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    completed = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        cwd=str(ROOT),
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def test_recorded_introduction_citation_renders_narrative_form() -> None:
    section = _introduction()
    assert RECORDED_CITE in section
    assert "p." not in section
    entries = _entries("synth-mark-brief-v1", "SYN6004AA")
    marker = {"source_id": RECORDED_SOURCE, "form": "narrative", "page": ""}
    assert _cite([marker], entries) == RECORDED_CITE


def _ada_smith_same_year() -> tuple[dict[str, str], dict[str, str]]:
    first = {
        "source_id": "smith-apples",
        "author": "Ada Smith",
        "year": "2018",
        "title": "Apples",
    }
    second = {
        "source_id": "smith-bananas",
        "author": "Ada Smith",
        "year": "2018",
        "title": "Bananas",
    }
    return first, second


def test_catalog_keeps_year_letters_only_for_cited_works() -> None:
    first, second = _ada_smith_same_year()
    sources = [first, second]
    cited = ["smith-apples", "smith-bananas"]
    assert harvard_cite(sources, {"source_id": "smith-bananas"}, cited_ids=cited) == (
        "(Smith, 2018b)"
    )
    assert [entry.text for entry in harvard_reference_entries(sources, cited_ids=cited)] == [
        _ref_line({**first, "year": "2018a"}),
        _ref_line({**second, "year": "2018b"}),
    ]

    assert harvard_cite(sources, {"source_id": "smith-apples"}, cited_ids=["smith-apples"]) == (
        "(Smith, 2018)"
    )
    assert [
        entry.text for entry in harvard_reference_entries(sources, cited_ids=["smith-apples"])
    ] == [_ref_line(first)]

    assert harvard_cite(sources, {"source_id": "smith-apples"}) == "(Smith, 2018a)"
    assert harvard_cite(sources, {"source_id": "smith-bananas"}) == "(Smith, 2018b)"


def test_structured_authors_render_in_cite_them_right_form() -> None:
    mosepele = {
        "source_id": "S3",
        "authors": [
            {"family": "Mosepele", "given": "K."},
            {"family": "Moyle", "given": "P.B."},
            {"family": "Merron", "given": "G.S."},
        ],
        "year": "2009",
        "title": "Fish, floods, and ecosystem engineers",
        "container": "BioScience",
        "volume": "59",
        "issue": "1",
        "pages": "53-64",
        "doi": "10.1525/bio.2009.59.1.9",
    }
    line = _ref_lines(["S3"], [mosepele])[0]
    assert line.startswith("Mosepele, K., Moyle, P.B. and Merron, G.S. (2009) ")
    assert "K. Mosepele" not in line

    one = {
        "source_id": "one",
        "authors": [{"family": "Kgathi", "given": "D.L."}],
        "year": "2006",
        "title": "Water allocation",
    }
    two = {
        "source_id": "two",
        "authors": [
            {"family": "Saeed", "given": "Muhammad Amad"},
            {"family": "Kersten", "given": "Wolfgang"},
        ],
        "year": "2019",
        "title": "Drivers",
    }
    four = {
        "source_id": "four",
        "authors": [
            {"family": "Alpha", "given": "Ann"},
            {"family": "Beta", "given": "Bea"},
            {"family": "Gamma", "given": "Cal"},
            {"family": "Delta", "given": "Dee"},
        ],
        "year": "2020",
        "title": "Four works",
    }
    special = {
        "source_id": "special",
        "authors": [
            {"family": "Picard", "given": "Jean-Luc"},
            {"family": "Saraçoğlu", "given": "Öztürk"},
        ],
        "year": "2021",
        "title": "Initials edge cases",
    }
    orgs = {
        "source_id": "orgs",
        "authors": [
            {"organisation": "Org A"},
            {"organisation": "Org B"},
            {"organisation": "Org C"},
        ],
        "year": "2022",
        "title": "Joint report",
    }
    assert _ref_lines(["one"], [one]) == ["Kgathi, D.L. (2006) Water allocation."]
    assert _ref_lines(["two"], [two]) == ["Saeed, M.A. and Kersten, W. (2019) Drivers."]
    four_line = _ref_lines(["four"], [four])[0]
    assert four_line == "Alpha, A., Beta, B., Gamma, C. and Delta, D. (2020) Four works."
    assert "et al." not in four_line
    assert _ref_lines(["special"], [special]) == [
        "Picard, J.-L. and Saraçoğlu, Ö. (2021) Initials edge cases."
    ]
    assert _ref_lines(["orgs"], [orgs]) == ["Org A, Org B and Org C (2022) Joint report."]


def test_harvard_catalog_round_trip_and_import_hygiene() -> None:
    journal = {
        "source_id": "doi:10.1000/stake",
        "short_id": "S1",
        "author": "YILMAZ, D.",
        "year": "2024",
        "title": "Stakeholder mapping",
        "container": "Journal of Practice",
        "volume": "8",
        "issue": "1",
        "pages": "2-9",
        "doi": "10.1000/stake",
    }
    book = {
        "source_id": "book-1",
        "short_id": "S2",
        "authors": [
            {"family": "GARCIA-LOPEZ", "given": "Ana"},
            {"family": "O'CONNOR", "given": "Patrick"},
        ],
        "year": "2023",
        "title": "Port governance",
        "edition": "2nd",
        "place": "Bristol",
        "publisher": "Harbour Press",
    }
    web = {
        "source_id": "web-1",
        "short_id": "S3",
        "author": "World Bank",
        "organisation": True,
        "year": "2022",
        "title": "Corridor review",
        "url": "https://example.org/corridor",
        "accessed": "17 May 2022",
    }
    disambig_a = {
        "source_id": "smith-a",
        "short_id": "S4",
        "author": "Ada Smith",
        "year": "2021",
        "title": "Apples in trade",
    }
    disambig_b = {
        "source_id": "smith-b",
        "short_id": "S5",
        "author": "Ada Smith",
        "year": "2021",
        "title": "Bananas in trade",
    }

    assert normalize_author("YILMAZ, D.") == "Yilmaz, D."
    assert normalize_author("GARCIA-LOPEZ", surname_only=True) == "Garcia-Lopez"
    styled = format_reference(journal)
    assert styled.text == (
        "Yilmaz, D. (2024) 'Stakeholder mapping', Journal of Practice, 8(1), pp. 2\u20139. "
        "Available at: https://doi.org/10.1000/stake"
    )
    assert style_reference_line(styled.text, [journal]).runs == styled.runs

    sources = [journal, book, web, disambig_b, disambig_a]
    assert harvard_cite(sources, {"source_id": "S1"}) == "(Yilmaz, 2024)"
    assert (
        harvard_cite(sources, {"source_id": "S2", "form": "narrative"})
        == "Garcia-Lopez and O'Connor (2023)"
    )
    assert harvard_cite(sources, {"source_id": "S4"}) == "(Smith, 2021a)"
    assert harvard_cite(sources, {"source_id": "S5"}) == "(Smith, 2021b)"

    entries = harvard_reference_entries(sources)
    assert len(entries) == 5
    for entry in entries:
        assert "".join(r.text for r in entry.runs) == entry.text
        assert any(r.italic for r in entry.runs)
        assert style_reference_line(entry.text, sources).text == entry.text


@pytest.mark.contract
def test_cite_open_shares_canonical_author_particles() -> None:
    """Split citation modules reuse research.sources.AUTHOR_PARTICLES without duplicating a particle table."""
    from essay_writer.citations import pdf_metadata
    from essay_writer.research import sources as sources_mod

    for particle in ("vom", "des", "op", "zum", "van", "de"):
        assert particle in sources_mod.AUTHOR_PARTICLES

    citations_dir = ROOT / "src" / "essay_writer" / "citations"
    for mod_name in (
        "cite_open.py",
        "pdf_gaps.py",
        "pdf_extract.py",
        "pdf_folio_extract.py",
        "pdf_folio_verify.py",
        "pdf_metadata.py",
        "pdf_cache.py",
        "pdf_slice.py",
        "pdf_visual.py",
        "citation_grounding.py",
    ):
        mod_path = citations_dir / mod_name
        tree = ast.parse(mod_path.read_text(encoding="utf-8"))
        assigned_names = {
            target.id
            for node in tree.body
            if isinstance(node, ast.Assign)
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        assert "_AUTHOR_PARTICLES" not in assigned_names, mod_name
        assert "AUTHOR_PARTICLES" not in assigned_names, mod_name

    pdf_metadata_tree = ast.parse((citations_dir / "pdf_metadata.py").read_text(encoding="utf-8"))
    imported_particles = any(
        isinstance(node, ast.ImportFrom)
        and node.module == "essay_writer.research.sources"
        and any(alias.name == "AUTHOR_PARTICLES" for alias in node.names)
        for node in pdf_metadata_tree.body
    )
    assert imported_particles

    for particle in ("vom", "des", "op", "zum"):
        assert pdf_metadata.has_prose_prefix(f"Jan {particle} Berg and") is False
    assert pdf_metadata.has_prose_prefix("Smith et al") is False
    assert pdf_metadata.has_prose_prefix("as argued by Smith") is True
