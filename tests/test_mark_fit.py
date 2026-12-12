"""Brief weight-table fit on the landed writing pack. Stable ids: AC1–AC4.

The synth-mark fixture brief and its frozen drafts live under
tests/fixtures/. Everything here is fixture-only synthetic. A weighted
section the draft does not carry is a note, never a block.
"""

import json
import re
from pathlib import Path

from helpers import open_sequence

from essay_writer.brief.mark_scheme_fit import (
    mark_fit_notes,
    missing_weighted_sections,
    unweighted_headings,
    weighted_sections,
)
from essay_writer.word.validate import essay_pack_validate
from essay_writer.workspace.paths import essay_dir

REPO = Path(__file__).resolve().parents[1]
FIXTURES = REPO / "tests" / "fixtures"
MODULE = "SYN6004AA"
BRIEF = (FIXTURES / "synth-mark-brief-v1.md").read_text(encoding="utf-8")
KEY = json.loads((FIXTURES / "synth-mark-answer-key-v1.json").read_text(encoding="utf-8"))
EXPECTED = ("Introduction", "Drivers of sustainability-centric SCM")


def _plant(workspace: Path, text: str = BRIEF) -> str:
    folder = essay_dir(MODULE)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(text, encoding="utf-8")
    return open_sequence(MODULE)


def _sections(name: str) -> list[dict[str, str]]:
    """A frozen draft as pack sections: level-two headings only, no title line."""
    text = (FIXTURES / str(KEY["drafts"][name]["file"])).read_text(encoding="utf-8")
    parts = re.split(r"^## ", text, flags=re.MULTILINE)[1:]
    sections: list[dict[str, str]] = []
    for part in parts:
        heading, _sep, body = part.partition("\n")
        sections.append({"heading": heading.strip(), "body": body.strip()})
    return sections


def _pack(seq: str, sections: list[dict[str, str]]) -> dict:
    return {
        "essay_id": seq,
        "title": "Sustainability and the chain",
        "referencing": "harvard",
        "assessment": "Individual report",
        "genre": "report",
        "conclusion": "open",
        "sections": sections,
    }


def test_the_fixture_brief_prints_its_weights():
    """AC1. The seven fixture weights are read, and headings are not weights."""
    weights = weighted_sections(BRIEF)
    assert [row["name"] for row in weights] == [
        "Introduction",
        "Drivers of sustainability-centric SCM",
        "Benefits of integrating sustainability",
        "Integration to competitive advantage",
        "Recession relevance",
        "Conclusion",
        "Presentation and referencing",
    ]
    assert [row["weight"] for row in weights] == [5, 20, 20, 30, 10, 5, 10]
    assert weighted_sections("Genre: essay\nWrite 2,000 words.\n") == []
    assert KEY["label"] == "fixture-only synthetic"
    assert "fixture-only" in BRIEF.casefold()


def test_frozen_drafts_match_the_answer_key():
    """AC2. Weak misses two weighted sections; mid and strong miss none."""
    weights = weighted_sections(BRIEF)
    for name, expected in KEY["drafts"].items():
        missing = missing_weighted_sections(_sections(name), weights)
        assert [row["name"] for row in missing] == expected["missing_weighted"], name


def test_ac3_a_missing_weighted_section_is_a_note_not_a_block(workspace):
    """AC3. The student path names the gap in notes, and no block is added for it."""
    seq = _plant(workspace)
    report = essay_pack_validate(seq, _pack(seq, _sections("weak")), "preview")
    notes = [item for item in report["notes"] if item["code"] == "mark-fit-section"]
    assert len(notes) == 2
    reasons = " ".join(item["reason"] for item in notes)
    assert "Integration to competitive advantage" in reasons
    assert "30%" in reasons
    assert "Recession relevance" in reasons
    assert [item for item in report["blockers"] if item["code"] == "mark-fit-section"] == []


def test_ac4_a_brief_without_weights_adds_no_note(workspace):
    """AC4. Daily use with no weight table stays quiet."""
    seq = _plant(workspace, "Genre: report\nQuestion: How do chokepoints constrain the corridor?\n")
    assert mark_fit_notes(seq, _sections("weak"), []) == []
    assert weighted_sections("") == []


def test_ac5_an_unweighted_heading_is_named_and_diary_stays_diary(workspace):
    """AC5. A heading the brief does not weight is a note; a diary brief gets none."""
    weights = weighted_sections(BRIEF)
    assert unweighted_headings(_sections("offbrief"), weights) == [
        "Literature review",
        "Recommendations",
    ]
    for name in ("weak", "mid", "strong"):
        assert unweighted_headings(_sections(name), weights) == [], name

    diary_brief = (
        "Genre: reflective diary\n"
        "Question: Reflect on the decisions in the watch.\n"
        "Section weights:\n"
        "| Section | Weight |\n"
        "| --- | ---: |\n"
        "| Entry one | 50% |\n"
        "| Entry two | 50% |\n"
    )
    seq = _plant(workspace, diary_brief)
    assert mark_fit_notes(seq, _sections("offbrief"), []) == []


def test_ac6_the_reviewer_prompt_names_weighted_gaps_and_invents_no_band():
    """AC6. The reviewer may name a weighted gap. It invents no band or weight."""
    from essay_writer.stages.stage_llm import stage_settings
    from essay_writer.word.review import REVIEW_PROMPT

    assert "may name a weighted section the draft does not carry" in REVIEW_PROMPT
    assert "does not fail the review by itself" in REVIEW_PROMPT
    assert "Do not invent a band descriptor, a criterion, or a weight" in REVIEW_PROMPT
    assert "invent-forbid" not in (REVIEW_PROMPT).casefold()
    assert stage_settings("eqr")["prompt_overlay"] == REVIEW_PROMPT


def test_ac7_a_named_supply_chain_is_required_by_the_brief(workspace):
    """AC7. The brief's chain list is read, and a generic draft gets one note."""
    from essay_writer.brief.mark_scheme_fit import chain_allow_list, generic_chain_note

    names = chain_allow_list(BRIEF)
    assert names[:3] == ["Inditex", "Zara", "Toyota"]
    assert "AstraZeneca" in names
    for name in ("weak",):
        assert generic_chain_note(_sections(name), BRIEF), name
    for name in ("mid", "strong", "offbrief"):
        assert generic_chain_note(_sections(name), BRIEF) is None, name

    seq = _plant(workspace)
    report = essay_pack_validate(seq, _pack(seq, _sections("weak")), "preview")
    chain_notes = [item for item in report["notes"] if item["code"] == "mark-fit-chain"]
    assert len(chain_notes) == 1
    assert "one named supply chain" in chain_notes[0]["reason"]
    assert [item for item in report["blockers"] if item["code"] == "mark-fit-chain"] == []
    clean = essay_pack_validate(seq, _pack(seq, _sections("strong")), "preview")
    assert [item for item in clean["notes"] if item["code"] == "mark-fit-chain"] == []


GENERIC_SOURCES = [
    {
        "id": "src-1",
        "author": "Web Desk",
        "year": "2025",
        "title": "Sustainable supply chains explained",
        "url": "https://example.org/supply-chains",
        "locator": "uploads/SYN6004AA/web.md",
    }
]
SPECIALIST_SOURCES = [
    {
        "id": "src-1",
        "author": "Lloyd's List",
        "year": "2025",
        "title": "Carrier fuel rules and container rates",
        "url": "https://lloydslist.example/rates",
        "locator": "uploads/SYN6004AA/lloyds.md",
    }
]


def test_ac8_a_specialist_source_class_is_read_and_flagged_softly(workspace):
    """AC8. The brief's source class is read; a generic source set gets one note."""
    from essay_writer.brief.mark_scheme_fit import specialist_source_classes, specialist_source_note

    assert specialist_source_classes(BRIEF) == [
        "Statista",
        "Lloyd's List",
        "Clarksons",
        "FT",
        "CILT Focus",
    ]
    assert specialist_source_note(BRIEF, GENERIC_SOURCES, _sections("weak"))
    assert specialist_source_note(BRIEF, SPECIALIST_SOURCES, _sections("mid")) is None
    # The strong fixture names the classes in its own prose.
    assert specialist_source_note(BRIEF, GENERIC_SOURCES, _sections("strong")) is None

    seq = _plant(workspace)
    report = essay_pack_validate(
        seq, {**_pack(seq, _sections("weak")), "sources": GENERIC_SOURCES}, "preview"
    )
    source_notes = [item for item in report["notes"] if item["code"] == "mark-fit-source"]
    assert len(source_notes) == 1
    assert "specialist industry source" in source_notes[0]["reason"]
    assert "Lloyd's List" in source_notes[0]["reason"]
    assert [item for item in report["blockers"] if item["code"] == "mark-fit-source"] == []


def test_ac9_the_fixture_band_is_4000_plus_or_minus_ten_percent():
    """AC9. The fixture's 4000 ±10% band is read as 3600–4400, with no new gate."""
    from essay_writer.citations.textutil import word_band_from_brief_text
    from essay_writer.word.rewrite_baseline import band_edges

    rules = word_band_from_brief_text(BRIEF)
    assert rules["limit"] == 4000
    assert band_edges(rules) == (3600, 4400)
    assert "tables, figures, and references" in BRIEF


SMITH = (
    "Smith, J. (2020). Chokepoints and crude.\n"
    "This article presents Inditex's integration of supplier audits into the buying decision "
    "as a competitive advantage that a single supplier cannot copy.\n"
    "It argues that the 2008 recession cut order runs, and that the audited suppliers kept "
    "their water and energy saving through the downturn.\n"
)


def _with_gathered_source(workspace, seq):
    from helpers import plant_gathered_source, write_upload

    plant_gathered_source(seq)
    write_upload(workspace, essay_id=MODULE, name="smith.md", text=SMITH)
    return {
        "id": "src-1",
        "origin": "upload",
        "locator": f"uploads/{MODULE}/smith.md",
        "author": "Smith, J.",
        "year": "2020",
        "quote": "Inditex's integration of supplier audits into the buying decision is a competitive advantage.",
    }


def test_target_a_word_manifest_keeps_submitted_sections_without_lifting(workspace):
    """AC10 (Target A). word_manifest keeps submitted sections and does not lift missing ones."""
    import essay_writer.specialists.writer as writer
    from essay_writer.word.word import word_manifest

    assert not hasattr(writer, "lift_missing_sections")
    seq = _plant(workspace)
    source = _with_gathered_source(workspace, seq)
    pack = {**_pack(seq, _sections("weak2")), "sources": [source]}
    prepared, report = word_manifest(seq, pack)
    sections = prepared["sections"]
    headings = [section["heading"] for section in sections]
    assert headings == [section["heading"] for section in pack["sections"]]
    assert [section["body"] for section in sections] == [
        section["body"] for section in pack["sections"]
    ]
    assert "Integration to competitive advantage" not in headings
    assert "Recession relevance" not in headings
    assert "mark_fit_lift" not in prepared
    notes = mark_fit_notes(seq, report["sections"], [source])
    section_notes = [item for item in notes if item["code"] == "mark-fit-section"]
    assert len(section_notes) == 2


def test_target_b_word_manifest_keeps_sections_and_strong_stays_clean(workspace):
    """AC11 (Target B). The start notes are named, word_manifest keeps submitted sections, strong stays clean."""
    from essay_writer.word.review import REVIEW_PROMPT
    from essay_writer.word.word import word_manifest

    seq = _plant(workspace)
    source = _with_gathered_source(workspace, seq)
    weak = {**_pack(seq, _sections("weak2")), "sources": [source]}
    start = mark_fit_notes(seq, weak["sections"], [source])
    assert len(start) == 2
    assert KEY["targets"]["B"]["start_mark_fit_notes"] == len(start)
    # The review path names a weighted gap, and it names no invented band.
    assert "weighted section the draft does not carry" in REVIEW_PROMPT
    assert all(
        "weight" not in item["reason"].casefold() or "weights" in item["reason"] for item in start
    )
    prepared, _report = word_manifest(seq, weak)
    assert [section["heading"] for section in prepared["sections"]] == [
        section["heading"] for section in weak["sections"]
    ]
    assert [section["body"] for section in prepared["sections"]] == [
        section["body"] for section in weak["sections"]
    ]
    remaining = mark_fit_notes(seq, prepared["sections"], [source])
    assert len(remaining) == len(start)

    strong = {**_pack(seq, _sections("strong")), "sources": [source]}
    assert mark_fit_notes(seq, strong["sections"], [source]) == []
    strong_prepared, _strong_report = word_manifest(seq, strong)
    assert [section["heading"] for section in strong_prepared["sections"]] == [
        section["heading"] for section in strong["sections"]
    ]


OKAVANGO_BRIEF = (FIXTURES / "okavango-brief-v1.md").read_text(encoding="utf-8")


def _okavango_sections(name: str) -> list[dict[str, str]]:
    text = (FIXTURES / f"okavango-{name}-v1.md").read_text(encoding="utf-8")
    parts = re.split(r"^## ", text, flags=re.MULTILINE)[1:]
    sections: list[dict[str, str]] = []
    for part in parts:
        heading, _sep, body = part.partition("\n")
        sections.append({"heading": heading.strip(), "body": body.strip()})
    return sections


def test_target_c_named_case_generalises_to_a_second_fixture(workspace):
    """AC12 (Target C). A non-MAR named case is read, and a generic draft is noted softly."""
    from essay_writer.brief.mark_scheme_fit import generic_case_note, named_case_kind

    assert named_case_kind(OKAVANGO_BRIEF) == "case"
    assert named_case_kind(BRIEF) is None
    assert generic_case_note(_okavango_sections("weak"), OKAVANGO_BRIEF)
    assert generic_case_note(_okavango_sections("strong"), OKAVANGO_BRIEF) is None
    # The MAR chain rule stays the chain rule, and a named draft stays clean.
    assert generic_case_note(_sections("weak"), BRIEF) is None
    assert generic_case_note(_sections("weak2"), BRIEF) is None

    seq = _plant(workspace)
    report = essay_pack_validate(seq, _pack(seq, _sections("weak")), "preview")
    assert [item for item in report["notes"] if item["code"] == "mark-fit-case"] == []
    assert [item for item in report["notes"] if item["code"] == "mark-fit-chain"]

    oka_seq = open_sequence("PHIL5001HK")
    folder = essay_dir("PHIL5001HK")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(OKAVANGO_BRIEF, encoding="utf-8")
    oka_report = essay_pack_validate(
        oka_seq,
        {
            "essay_id": oka_seq,
            "title": "Whose interests count",
            "referencing": "harvard",
            "assessment": "Individual essay",
            "genre": "essay",
            "conclusion": "open",
            "sections": _okavango_sections("weak"),
        },
        "preview",
    )
    case_notes = [item for item in oka_report["notes"] if item["code"] == "mark-fit-case"]
    assert len(case_notes) == 1
    assert "named case" in case_notes[0]["reason"]
    assert "Okavango Delta" in case_notes[0]["reason"]
    assert [item for item in oka_report["blockers"] if item["code"] == "mark-fit-case"] == []


def test_target_a_also_holds_on_the_locked_weak_fixture(workspace):
    """AC13. On the weak fixture word_manifest keeps submitted sections and leaves the section notes."""
    from essay_writer.word.word import word_manifest

    seq = _plant(workspace)
    source = _with_gathered_source(workspace, seq)
    pack = {**_pack(seq, _sections("weak")), "sources": [source]}
    before = [
        item
        for item in mark_fit_notes(seq, pack["sections"], [source])
        if item["code"] == "mark-fit-section"
    ]
    assert len(before) == 2
    prepared, _report = word_manifest(seq, pack)
    assert [section["heading"] for section in prepared["sections"]] == [
        section["heading"] for section in pack["sections"]
    ]
    after = mark_fit_notes(seq, prepared["sections"], [source])
    assert len([item for item in after if item["code"] == "mark-fit-section"]) == 2
    codes = [item["code"] for item in after]
    assert "mark-fit-source" in codes
    assert "mark-fit-chain" in codes


def _hundred_word_name() -> list[str]:
    return [f"word{index:02d}" for index in range(100)]


def test_the_heading_match_boundary_is_seventy_percent():
    """A heading matches at 70% of the brief name's content words, and not at 69%."""
    words = _hundred_word_name()
    weights = [{"name": " ".join(words), "weight": 10}]

    def heading(count: int) -> list[dict[str, str]]:
        return [{"heading": " ".join(words[:count]), "body": "Kept."}]

    assert missing_weighted_sections(heading(69), weights)
    assert missing_weighted_sections(heading(70), weights) == []
    assert missing_weighted_sections(heading(71), weights) == []


def test_normalization_and_a_brief_name_inside_the_heading_both_match():
    """Case, hyphens, and a longer heading still match the brief's section name."""
    weights = [{"name": "Drivers of sustainability-centric SCM", "weight": 20}]
    exact = [{"heading": "Drivers of sustainability-centric SCM", "body": "Kept."}]
    folded = [{"heading": "DRIVERS OF SUSTAINABILITY CENTRIC SCM", "body": "Kept."}]
    inside = [{"heading": "The drivers of sustainability-centric SCM today", "body": "Kept."}]
    assert missing_weighted_sections(exact, weights) == []
    assert missing_weighted_sections(folded, weights) == []
    assert missing_weighted_sections(inside, weights) == []
    assert unweighted_headings(inside, weights) == []


def test_one_heading_can_match_two_weighted_sections():
    """A heading that contains two brief names satisfies both, and is not an extra heading."""
    weights = [
        {"name": "Context", "weight": 20},
        {"name": "Context and drivers", "weight": 30},
    ]
    sections = [{"heading": "Context and drivers", "body": "Kept."}]
    assert missing_weighted_sections(sections, weights) == []
    assert unweighted_headings(sections, weights) == []


def test_a_duplicate_weighted_section_is_read_once():
    """The first printed weight wins. A repeated name is not a second section."""
    text = "Drivers 20%\nDrivers 30%\n| Drivers | 40% |\n"
    assert weighted_sections(text) == [{"name": "Drivers", "weight": 20}]


def test_presentation_referencing_overall_and_total_are_not_body_sections():
    """Those rows are not sections a draft is asked to add."""
    text = "\n".join(
        (
            "Presentation 10%",
            "Referencing 5%",
            "Overall 10%",
            "Total 100%",
            "Introduction 70%",
        )
    )
    missing = missing_weighted_sections([], weighted_sections(text))
    assert [row["name"] for row in missing] == ["Introduction"]


def test_a_reflective_diary_stays_silent(workspace):
    """A diary keeps its own parts. A weight table on that brief adds no note."""
    seq = _plant(
        workspace,
        "Genre: reflective diary\nQuestion: Reflect on the decisions in the watch.\nDrivers 20%\n",
    )
    assert mark_fit_notes(seq, [{"heading": "Other", "body": "Kept."}], []) == []


def test_a_brief_with_no_weights_stays_silent(workspace):
    """No weight list means no section note and no extra-heading note."""
    seq = _plant(
        workspace,
        "Genre: report\nQuestion: How do chokepoints constrain the corridor?\n",
    )
    assert mark_fit_notes(seq, [{"heading": "Literature review", "body": "Kept."}], []) == []


def test_highest_band_is_never_a_section_weight(workspace):
    """A distinction or merit line is a grade band. It is not a weighted section."""
    import inspect

    from essay_writer.brief.assignment_gate import read_assignment
    from essay_writer.brief.mark_scheme_fit import assignment_weight_text

    seq = _plant(
        workspace,
        "Genre: report\nQuestion: How do chokepoints constrain the corridor?\n",
    )
    (essay_dir(MODULE) / "mark-scheme.md").write_text(
        "Distinction 70-100\nMerit 60-69\nDrivers 20%\nDistinction 70%\n",
        encoding="utf-8",
    )
    record = read_assignment(seq)
    assert str(record["highest_band"]).casefold() == "distinction"
    assert weighted_sections("Distinction 70%\nMerit 60%\n") == []
    assert weighted_sections("Distinction 70-79%") == []
    assert weighted_sections("High Distinction 70-79%") == []
    assert weighted_sections("Distinction: 70-79%") == []
    assert [row["name"] for row in weighted_sections(assignment_weight_text(seq))] == ["Drivers"]
    found = mark_fit_notes(seq, [{"heading": "Introduction", "body": "Kept."}], [])
    reasons = " ".join(item["reason"] for item in found)
    assert "Drivers" in reasons
    assert "20%" in reasons
    assert "Distinction" not in reasons
    assert "Merit" not in reasons
    source = inspect.getsource(mark_fit_notes)
    assert "highest_band" not in source
    assert "_weights_block" not in source
    assert "_scheme_percentages" not in source


def test_chain_case_and_source_notes_stay_notes(workspace):
    """The chain, named-case, and specialist-source notes stay notes."""
    from essay_writer.brief.mark_scheme_fit import generic_case_note

    seq = _plant(workspace)
    notes = mark_fit_notes(seq, _sections("weak"), GENERIC_SOURCES)
    codes = [item["code"] for item in notes]
    assert "mark-fit-chain" in codes
    assert "mark-fit-source" in codes
    case_brief = "Discuss one named company. For example: Acme or Northwind."
    case = generic_case_note([{"heading": "Draft", "body": "A company in general."}], case_brief)
    assert case is not None
    assert "one named company" in case
    assert "Acme" in case
    assert "Northwind" in case
