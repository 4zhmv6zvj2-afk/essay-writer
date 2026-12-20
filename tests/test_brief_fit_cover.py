"""Cover fields the brief already asked for. Stable ids: AC1–AC3.

A brief that asks for a candidate number, an enrolment number, or a
matriculation number is asking for the registration field. The same field the
essay door stores and prints. Nothing is added when the brief is silent or says
to leave the number off.
"""

from pathlib import Path

from helpers import ESSAY

from essay_writer.brief.assignment_gate import resolve_cover_spec
from essay_writer.brief.cover_spec import missing_cover_fields_from_resolved, title_page_spec

BRIEF = (
    "Genre: report\n"
    "Question: How do chokepoints constrain the corridor?\n"
    "Title page: candidate number, module code, and word count.\n"
)


def _plant(workspace: Path, text: str) -> None:
    folder = workspace / "Essay-writer" / ESSAY
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(text, encoding="utf-8")


def test_the_named_cover_field_is_a_registration_number():
    """AC1. Candidate, enrolment, and matriculation numbers are the registration field."""
    for ask in (
        "Title page: candidate number and word count.",
        "Title page: candidate numbers.",
        "Title page: enrolment number.",
        "Title page: enrollment number.",
        "Title page: matriculation number.",
    ):
        spec = title_page_spec(ask)
        assert spec["registration"] is True, ask
        assert "registration" in spec["fields"], ask
    silent = title_page_spec("Title page: module code and word count.")
    assert silent["registration"] is False
    assert "registration" not in silent["fields"]


def test_a_negated_ask_is_not_an_ask():
    """AC2. "Do not include your candidate number" stays no field."""
    spec = title_page_spec("Do not include your candidate number on the title page.")
    assert spec["registration"] is False
    assert "registration" not in spec["fields"]


def test_ac3_a_missing_named_field_blocks_word_until_supplied(workspace):
    """AC3. Word asks for the named field, and accepts the number the student supplies."""
    _plant(workspace, BRIEF)

    def _missing(pack: dict, report: dict) -> list[str]:
        return missing_cover_fields_from_resolved(
            resolve_cover_spec(ESSAY, pack, report, fallback_to_brief_spec=False)
        )

    missing = _missing({}, {"word_count": {}})
    assert "registration number" in missing
    supplied = {"registration_number": "102938"}
    assert "registration number" not in _missing(supplied, {"word_count": {}})
    student = {"student_number": "102938"}
    assert "registration number" not in _missing(student, {"word_count": {}})


def test_mark_scheme_anonymous_marking_overrides_brief_student_name(workspace: Path) -> None:
    from essay_writer.brief.assignment_gate import read_assignment

    _plant(
        workspace,
        "Module code: MOD1011AA\nGenre: essay\n"
        "Title page: student name, module code.\n"
        "Question: Evaluate congestion pricing.\n",
    )
    folder = workspace / "Essay-writer" / ESSAY
    (folder / "mark-scheme.md").write_text(
        "Anonymous marking: do not include your student name on the cover page.\n"
        "Distinction (70%+): Original argument.\n",
        encoding="utf-8",
    )
    record = read_assignment(ESSAY)
    assert record["title_page"]["name"] == "forbidden"
    assert "name" not in record["title_page"]["fields"]


def test_cover_spec_negations_abbreviations_roles_and_negative_prose_guards(
    workspace: Path,
) -> None:
    from essay_writer.brief.assignment_gate import read_assignment
    from essay_writer.brief.cover_spec import layout_spec, module_title_from_brief

    # Negated cover fields must not appear in fields.
    neg_fields = title_page_spec(
        "Title page: include module code and student number. "
        "The title page must not include the word count or assignment title, and must not include your name.\n"
    )
    assert "module_code" in neg_fields["fields"]
    assert neg_fields["registration"] is True
    assert neg_fields["name"] == "forbidden"
    assert "word_count" not in neg_fields["fields"]
    assert "assignment_title" not in neg_fields["fields"]

    # Abbreviation period ("Student No.") does not truncate subsequent fields.
    abbrev = title_page_spec(
        "The cover page should include your Student No., module code, and word count."
    )
    assert {"registration", "module_code", "word_count"}.issubset(set(abbrev["fields"]))

    # Clause-scoped _NAME_OFF preserves earlier fields in the same sentence.
    clause = title_page_spec(
        "Title page: include module code, programme, tutor name, and submission date, not your name."
    )
    assert clause["name"] == "forbidden"
    assert clause["programme"] is True
    assert "Tutor name" in clause["labels"]
    assert "Submission date" in clause["labels"]

    # Non-student role ("module leader's name") does not require student name.
    leader = title_page_spec("Title page: module code, module leader's name, and word count.")
    assert leader["name"] == "silent"
    assert "name" not in leader["fields"]
    assert any("leader" in label.casefold() for label in leader["labels"])

    # Negated anonymous marking + Module Name + Degree.
    neg_anon_brief = (
        "Module Code: COMP-3012\n"
        "Module Name: Distributed Systems\n"
        "Degree: BSc Computer Science\n"
        "Marking Note: Anonymous marking does not apply; include your student name on the cover page.\n"
        "Cover page: module code, module title, student name, degree.\n"
    )
    neg_anon = title_page_spec(neg_anon_brief)
    assert neg_anon["name"] == "required"
    assert neg_anon["programme"] is True
    assert module_title_from_brief(neg_anon_brief) == "Distributed Systems"

    # Negative guards: body prose must not trigger registration, justify, or rubric label leakage.
    body_traps = title_page_spec(
        "Module code: SOC1010\n"
        "General Support: Contact Student Services with your student ID if you experience technical issues.\n"
        "Data privacy note: student IDs in the survey dataset have been anonymised.\n"
        "Cite the company's registration number from Companies House.\n"
        "Cover page: include module code and module title only.\n\n"
        "## Marking Criteria\n"
        "| Criterion | 70%+ | 60-69% |\n| --- | --- | --- |\n"
        "| Presentation | Title page, abstract, and executive summary are coherent | Clear layout |\n"
    )
    assert body_traps["registration"] is False
    assert "Abstract" not in body_traps["labels"]
    assert all("executive summary" not in label.casefold() for label in body_traps["labels"])
    assert layout_spec("Your text should justify the strategic choice.") == {}
    assert layout_spec("Body text must be fully justified.")["justify"] is True

    # Bulleted/bold Programme line populates record["programme"].
    _plant(
        workspace,
        "Module code: MOD1011AA\n- **Programme:** BSc Finance\n"
        "Genre: essay\nTitle page: module code, programme.\n"
        "Question: Assess capital adequacy.\n",
    )
    prog_rec = read_assignment(ESSAY)
    assert prog_rec.get("programme") == "BSc Finance"

    # Contact email inside a Title page ask keeps registration=True; outside admin note stays False.
    contact_cover = title_page_spec("Title page: include your student ID and contact email.")
    assert contact_cover["registration"] is True
    assert "registration" in contact_cover["fields"]

    outside_admin = title_page_spec(
        "Email the department with your student ID for extension queries.\n"
        "Title page: module code and word count.\n"
    )
    assert outside_admin["registration"] is False
    assert "registration" not in outside_admin["fields"]

    # Anonymous marking stays active when trailing clause says "student name is not required".
    anon_colon = title_page_spec("Anonymous marking: student name is not required.")
    assert anon_colon["name"] == "forbidden"

    # Standalone "must not include" negations and mid-sentence comma name exclusions.
    assert title_page_spec("The title page must not include the word count.")["fields"] == []
    assert title_page_spec("The title page must not include the assignment title.")["fields"] == []
    mid_neg = title_page_spec("Title page: include module code, not your name, and word count.")
    assert mid_neg["name"] == "forbidden"
    assert set(mid_neg["fields"]) == {"module_code", "word_count"}
