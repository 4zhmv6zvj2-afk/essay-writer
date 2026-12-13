"""Brief-named report sections are the report headings. Stable ids: AC1–AC3.

A report brief or mark scheme that lists its sections is read as those section
names, so the draft carries them. A diary keeps its entry names, an essay keeps
none, and a workshop list is not a section list. Nothing is invented.
"""

from pathlib import Path

from essay_writer.brief.assignment_gate import read_assignment
from essay_writer.brief.brief_contract import named_heading_issues, stage_contract_refusal
from essay_writer.workspace.paths import essay_dir

REPORT = (
    "Genre: report\n"
    "Question: How do chokepoints constrain the corridor?\n"
    "Sections:\n"
    "- Purpose\n"
    "- Findings\n"
    "- Discussion\n"
    "- Conclusion\n"
)
SCHEME_ONLY = "Genre: report\nQuestion: How do chokepoints constrain the corridor?\n"
SCHEME = "Sections:\n- Purpose\n- Findings\n- Discussion\n"
WORKSHOPS = (
    "Genre: report\n"
    "Question: How do chokepoints constrain the corridor?\n"
    "Workshop topics\n"
    "1. Quay watch\n"
    "2. Tide log\n"
)
DIARY = (
    "Genre: reflective diary\n"
    "Question: Reflect on the decisions in the watch.\n"
    "Entries:\n"
    "- Quay watch\n"
    "- Tide log\n"
)
ESSAY = (
    "Genre: essay\n"
    "Question: Should the council publish the figure?\n"
    "Sections:\n"
    "- Purpose\n"
    "- Findings\n"
)


def _plant(workspace: Path, module: str, brief: str, scheme: str = "") -> str:
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(brief, encoding="utf-8")
    if scheme:
        (folder / "mark-scheme.md").write_text(scheme, encoding="utf-8")
    return f"{module}-1"


def test_a_report_carries_the_sections_the_brief_names(workspace):
    """AC1. Listed report sections are the headings; a different heading is refused."""
    seq = _plant(workspace, "REP9101AA", REPORT)
    names = ["Purpose", "Findings", "Discussion", "Conclusion"]
    record = read_assignment(seq)
    assert record["named_entries"] == names
    assert record["named_parts_source"] == "report"
    assert named_heading_issues(seq, names) == []
    issues = named_heading_issues(seq, ["Introduction", "Findings", "Discussion", "Conclusion"])
    assert issues and "Purpose" in issues[0]
    assert stage_contract_refusal(seq, "3", "A plan with no section names.")["refused"] == (
        "named-parts"
    )
    # The purpose-and-scope lock is not refused on section names.
    assert stage_contract_refusal(seq, "2", "Purpose and scope are fixed.") is None


def test_a_mark_scheme_list_counts_and_a_workshop_list_does_not(workspace):
    """AC2. The scheme lists sections; a workshop list is not a section list."""
    seq = _plant(workspace, "REP9102AA", SCHEME_ONLY, SCHEME)
    record = read_assignment(seq)
    assert record["named_entries"] == ["Purpose", "Findings", "Discussion"]
    assert named_heading_issues(seq, ["Purpose", "Findings", "Discussion"]) == []

    other = _plant(workspace, "REP9103AA", WORKSHOPS)
    assert read_assignment(other)["named_entries"] == []
    assert named_heading_issues(other, ["Purpose", "Findings", "Discussion"]) == []


def test_ac3_diary_entries_and_essay_lists_stay_where_they_are(workspace):
    """AC3. A diary keeps entry names; an essay keeps no named parts."""
    diary = _plant(workspace, "DIA9104AA", DIARY)
    record = read_assignment(diary)
    assert record["named_entries"] == ["Quay watch", "Tide log"]
    assert record["named_parts_source"] == "diary"

    essay = _plant(workspace, "ESY9105AA", ESSAY)
    assert read_assignment(essay)["named_entries"] == []
    assert named_heading_issues(essay, ["Purpose", "Findings"]) == []


def test_report_section_names_strips_budget_parentheticals_and_accepts_numbered_headings(
    workspace,
) -> None:
    """Budget parentheticals strip cleanly, numbered report headings match, and report wording is used."""
    from essay_writer.brief.brief_contract import report_section_names

    budgeted = (
        "Genre: report\n"
        "Question: How do port disruptions affect regional supply chains?\n"
        "Required sections:\n"
        "1. Introduction (200 words)\n"
        "2. Findings (2024) (40%)\n"
        "3. Supply Chain Risk (UK) (25 marks)\n"
        "4. Conclusion (approx. 300 words, 15%)\n"
    )
    assert report_section_names(budgeted) == [
        "Introduction",
        "Findings (2024)",
        "Supply Chain Risk (UK)",
        "Conclusion",
    ]

    seq = _plant(workspace, "REP9106AA", budgeted)
    record = read_assignment(seq)
    assert record["named_entries"] == [
        "Introduction",
        "Findings (2024)",
        "Supply Chain Risk (UK)",
        "Conclusion",
    ]
    assert record["named_parts_source"] == "report"

    # Numbered report headings match the cleaned section names.
    assert (
        named_heading_issues(
            seq,
            [
                "1. Introduction",
                "2.1 Findings (2024)",
                "3) Supply Chain Risk (UK)",
                "4 Conclusion",
            ],
        )
        == []
    )

    # Generic Entry N headings on a report keep the shared prefix and use report wording.
    entry_issues = named_heading_issues(seq, ["Entry 1", "Entry 2", "Entry 3", "Entry 4"])
    assert entry_issues
    assert entry_issues[0].startswith("The brief names these parts:")
    assert "Use those report section names instead." in entry_issues[0]
    assert "Entry numbers are not those names." not in entry_issues[0]
    stage_ref = stage_contract_refusal(seq, "3", "Entry 1 covers the background.")
    assert stage_ref is not None and stage_ref["refused"] == "named-parts"
    assert stage_ref["reason"].startswith("The brief names these parts:")
    assert "Use those report section names instead." in stage_ref["reason"]
    assert "Entry numbers are not those names." not in stage_ref["reason"]
