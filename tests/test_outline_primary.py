"""Outline-primary stages 3 to 6. Stable ids: AC1–AC4.

AC1: an outline or base prose the student puts on the sequence is read, and
     the stage reply names it as the plan.
AC2: the student's headings keep their order in the Word pack. A section the
     outline does not name is reported, not dropped in silence.
AC3: no section is lifted from the brief and the body is not stretched from
     gathered files, with or without a student outline.
AC4: cited stretches stay untouched on stage saves and Word output, with or
     without a student outline.
"""

from __future__ import annotations

from helpers import open_sequence, picked

import essay_writer.brief.outline_primary as outline_primary_module
from essay_writer.brief.outline_primary import (
    apply_outline_primary,
    outline_primary,
    outline_speech,
    read_outline,
)
from essay_writer.shells import front_office_call
from essay_writer.stages.stage_notes import note_look
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.writing_basics import STAGE_ORDER
from essay_writer.workspace.paths import module_code, work_dir
from essay_writer.workspace.state import load_state, save_state

STUDENT = "Privacy risk reduces willingness to disclose personal data."
TOPIC_ONLY = "Surveys of privacy and personal data on government websites discuss trust."
FITS = "Privacy risk reduces willingness to disclose personal data when people use a public site."
OUTLINE = (
    "# Introduction\n"
    "Public forms ask for more data than the visitor expects.\n"
    "\n"
    "# What the form collects\n"
    "Base prose the student already wrote about the form.\n"
    "\n"
    "# Where willingness breaks\n"
    "# Conclusion\n"
)

BRIEF = (
    "Genre: report\n"
    "Assignment title: Individual report\n"
    "Question: Which public website asks for the most data?\n"
    "\n"
    "Drivers 30%\n"
    "Risks 30%\n"
    "Recommendations 40%\n"
)


def _source(seq: str, ident: str, author: str, year: str, quote: str) -> dict:
    module = module_code(seq)
    return {
        "id": ident,
        "author": author,
        "year": year,
        "title": author.split(",")[0],
        "locator": f"uploads/{module}/{ident}.md",
        "quote": quote,
        "origin": "upload",
    }


def _plant(seq: str) -> None:
    state = load_state(seq)
    state["research"] = {
        "summary": {
            "sources": [
                _source(seq, "beldad", "Beldad, A.", "2019", FITS),
                _source(seq, "peng", "Peng, W.", "2018", TOPIC_ONLY),
            ]
        },
        "full": None,
    }
    save_state(seq, state)


def _plant_brief(seq: str) -> None:
    from essay_writer.workspace.paths import essay_dir

    path = essay_dir(seq) / "brief.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(BRIEF, encoding="utf-8")


def _plant_outline(seq: str, text: str = OUTLINE) -> None:
    folder = work_dir(seq) / "student-outline"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "outline.md").write_text(text, encoding="utf-8")


def _write_paper(seq: str, source: dict) -> None:
    from pathlib import Path

    from essay_writer.workspace.paths import workspace_root

    path = workspace_root() / Path(source["locator"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"{source['author']} ({source['year']}) {source['title']}.\n{source['quote']}\n",
        encoding="utf-8",
    )


def _walk(seq: str, stop: str, *, stage3: str) -> None:
    for stage in STAGE_ORDER:
        if stage == stop:
            return
        base = stage3 if stage == "3" else "Saved from the brief."
        look = f"{base} This sentence belongs to stage {stage}."
        draft = essay_stage(seq, stage, "preview", look)
        assert draft["ok"] is True, (stage, draft)
        if stage == "5":
            assert draft["stored"] is True, draft
            continue
        saved = essay_stage(seq, stage, "save", look, **picked(draft))
        assert saved["stored"] is True, (stage, saved)


def _cited(name: str, year: str) -> str:
    return f"{STUDENT.rstrip('.')} ({name}, {year})."


def _review(seq: str, body: dict) -> dict:
    from essay_writer.word.word import word_manifest

    _pack, report = word_manifest(seq, body)
    return report


def test_a_student_outline_is_read_as_the_plan(workspace):
    """AC1. The headings are read once, and the stage reply names them."""
    seq = open_sequence()
    assert outline_primary(seq) is False
    assert read_outline(seq) is None

    _plant_outline(seq)
    assert outline_primary(seq) is True
    outline = read_outline(seq)
    assert outline["headings"] == [
        "Introduction",
        "What the form collects",
        "Where willingness breaks",
        "Conclusion",
    ]
    assert "Base prose the student already wrote" in outline["prose"]
    assert outline["files"] == ["outline.md"]
    assert "Your outline is the plan" in (outline_speech(seq) or "")
    assert "each cited point stays short" not in (outline_speech(seq) or "")

    prose_seq = open_sequence()
    _plant_outline(prose_seq, "Base prose written by the student alone.\n")
    prose_speech = outline_speech(prose_seq) or ""
    assert "Your own prose is the base" in prose_speech
    assert "each cited point stays short" not in prose_speech

    _plant(seq)
    _walk(seq, "3", stage3=f"Use Beldad. {STUDENT}")
    draft = essay_stage(seq, "3", "preview", f"Use Beldad. {STUDENT}")
    assert draft["ok"] is True, draft
    assert draft["student_outline"]["headings"][0] == "Introduction"
    assert "Your outline is the plan" in draft["student_outline_line"]
    # Nothing invented: the outline is read, never rewritten.
    assert "Your outline is the plan" in draft["next"]


def test_the_student_heading_order_is_kept_in_the_pack(workspace):
    """AC2. The outline order wins, and an extra section is reported."""
    seq = open_sequence()
    _plant(seq)
    _plant_outline(seq)
    pack = {
        "essay_id": seq,
        "title": "Individual report",
        "assessment": "Individual report",
        "referencing": "harvard",
        "conclusion": "noted",
        "sections": [
            {"heading": "Conclusion", "body": "The form asks too much."},
            {"heading": "Where willingness breaks", "body": _cited("Beldad", "2019")},
            {"heading": "Something gathered", "body": "A paragraph from the papers."},
            {"heading": "Introduction", "body": "Forms ask for data."},
            {"heading": "What the form collects", "body": "The form asks for four fields."},
        ],
        "sources": [_source(seq, "beldad", "Beldad, A.", "2019", FITS)],
    }
    pinned = apply_outline_primary(seq, pack)
    assert pinned["applied"] is True
    headings = [section["heading"] for section in pinned["pack"]["sections"]]
    assert headings[:4] == [
        "Introduction",
        "What the form collects",
        "Where willingness breaks",
        "Conclusion",
    ]
    assert "Something gathered" in headings
    assert pinned["off_outline"] == ["Something gathered"]
    assert pinned["used"][0] == "Introduction"


def test_ac3_no_lifted_section_and_no_stretched_body_on_an_outline(workspace):
    """AC3. The brief weights a section the draft lacks. Nothing is lifted for it."""
    seq = open_sequence()
    _plant(seq)
    _plant_outline(seq)
    _plant_brief(seq)
    for ident, author, year, quote in (
        ("beldad", "Beldad, A.", "2019", FITS),
        ("peng", "Peng, W.", "2018", TOPIC_ONLY),
    ):
        _write_paper(seq, _source(seq, ident, author, year, quote))
    pack = {
        "essay_id": seq,
        "title": "Individual report",
        "assessment": "Individual report",
        "referencing": "harvard",
        "conclusion": "noted",
        "sections": [
            {"heading": "Introduction", "body": "Forms ask for data."},
            {"heading": "Conclusion", "body": "The form asks too much."},
        ],
        "sources": [_source(seq, "beldad", "Beldad, A.", "2019", FITS)],
    }
    report = _review(seq, pack)
    headings = [section["heading"] for section in report["sections"]]
    assert "Recommendations" not in headings
    assert "Drivers" not in headings
    assert report["student_outline"]["invented_lift"] is False
    assert report["student_outline"]["headings"][0] == "Introduction"
    # The outline headings stay in the student's order.
    assert headings[0] == "Introduction"


def test_ac4_cited_stretch_stays_untouched_with_or_without_outline(workspace):
    """AC4. A long cited stretch stays untouched on stage saves and Word output, with or without an outline."""
    seq = open_sequence()
    _plant(seq)
    _walk(seq, "5", stage3=f"Use Beldad. {STUDENT}")
    refused = essay_stage(seq, "5", "preview", _cited("Beldad", "2019"))
    assert refused["ok"] is False, refused
    assert refused["refused"] == "author-year"

    landed = essay_stage(seq, "5", "preview", f"{STUDENT.rstrip('.')} [@S1].")
    assert landed["stored"] is True, landed
    mini_review = (
        f"{STUDENT.rstrip('.')} [@S1]. "
        "Privacy risk also reduces willingness to disclose personal data on a public site "
        "[@S1]. "
        "Willingness to disclose personal data falls when privacy risk is high [@S1]."
    )

    # No student outline yet: stage 6 keeps the stretch, and word_manifest keeps
    # the cited stretch and does not lift missing sections or stretch the body.
    kept = front_office_call(
        "essay_stage",
        {
            "essay_id": seq,
            "stage": "6",
            "step": "preview",
            "look": mini_review,
        },
    )
    assert kept["ok"] is True, kept
    assert "cite_short" not in kept
    assert "student_outline" not in kept

    # The student drops the outline on the same sequence.
    _plant_outline(seq)
    draft = front_office_call(
        "essay_stage",
        {
            "essay_id": seq,
            "stage": "6",
            "step": "preview",
            "look": mini_review,
        },
    )
    assert draft["ok"] is True, draft
    assert note_look(seq, "6") == mini_review
    assert "cite_short" not in draft
    assert draft["student_outline"]["headings"][0] == "Introduction"

    word_seq = open_sequence()
    _plant(word_seq)
    _plant_brief(word_seq)
    for ident, author, year, quote in (
        ("beldad", "Beldad, A.", "2019", FITS),
        ("peng", "Peng, W.", "2018", TOPIC_ONLY),
    ):
        _write_paper(word_seq, _source(word_seq, ident, author, year, quote))

    long_cited = (
        f"{STUDENT.rstrip('.')} (Beldad, A., 2019). "
        "Privacy risk also reduces willingness to disclose personal data on a public site "
        "(Beldad, A., 2019). "
        "Willingness to disclose personal data falls when privacy risk is high "
        "(Beldad, A., 2019)."
    )
    plain_pack = {
        "essay_id": word_seq,
        "title": "Individual report",
        "assessment": "Individual report",
        "referencing": "harvard",
        "conclusion": "noted",
        "sections": [
            {"heading": "Introduction", "body": "Forms ask for data."},
            {"heading": "Where willingness breaks", "body": long_cited},
            {"heading": "Conclusion", "body": "The form asks too much."},
        ],
        "sources": [_source(word_seq, "beldad", "Beldad, A.", "2019", FITS)],
    }

    no_outline_report = _review(word_seq, plain_pack)
    no_outline_headings = [section["heading"] for section in no_outline_report["sections"]]
    assert "Recommendations" not in no_outline_headings
    assert "Drivers" not in no_outline_headings
    assert no_outline_report["sections"][1]["body"] == long_cited

    _plant_outline(word_seq)
    applied_outline = apply_outline_primary(word_seq, plain_pack)
    assert applied_outline["pack"]["sections"][1]["body"] == long_cited
    outline_report = _review(word_seq, plain_pack)
    assert outline_report["sections"][1]["body"] == long_cited

    assert not hasattr(outline_primary_module, "weave_short_cites")


def test_outline_primary_rejects_symlink_folder_caps_size_and_headings_and_skips_numbered_on_writing_sheet_draft(
    workspace,
    tmp_path,
) -> None:
    """outline_primary rejects symlinked folders, bounds file size/headings, and skips numbered prose in writing-sheet-draft.md."""
    from essay_writer.brief.outline_primary import (
        MAX_OUTLINE_FILE_BYTES,
        MAX_OUTLINE_HEADINGS,
        outline_paths,
    )

    # 1. Symlinked student-outline folder is rejected.
    seq_sym = open_sequence("MOD3001AA")
    real_folder = tmp_path / "external-outline"
    real_folder.mkdir()
    (real_folder / "outline.md").write_text("# Secret Heading\nProse.\n", encoding="utf-8")
    target_folder = work_dir(seq_sym) / "student-outline"
    target_folder.parent.mkdir(parents=True, exist_ok=True)
    target_folder.symlink_to(real_folder)
    assert outline_paths(seq_sym) == []
    assert read_outline(seq_sym) is None

    # 2. Oversized file is skipped, heading count is capped.
    seq_cap = open_sequence("MOD3002AA")
    folder_cap = work_dir(seq_cap) / "student-outline"
    folder_cap.mkdir(parents=True, exist_ok=True)
    (folder_cap / "huge.md").write_text("x" * (MAX_OUTLINE_FILE_BYTES + 1024), encoding="utf-8")
    many_headings = "\n".join(f"## Section {i}" for i in range(1, MAX_OUTLINE_HEADINGS + 40))
    (folder_cap / "many.md").write_text(many_headings + "\n", encoding="utf-8")
    parsed_cap = read_outline(seq_cap)
    assert parsed_cap is not None
    assert "huge.md" not in parsed_cap["files"]
    assert len(parsed_cap["headings"]) == MAX_OUTLINE_HEADINGS

    # 3. Machine-written writing-sheet-draft.md ignores _NUMBERED prose lines while keeping ## headings.
    seq_ws = open_sequence("MOD3003AA")
    folder_ws = work_dir(seq_ws) / "student-outline"
    folder_ws.mkdir(parents=True, exist_ok=True)
    (folder_ws / "writing-sheet-draft.md").write_text(
        "## 1. Executive Summary\n\n"
        "1. Split volume across two ports\n\n"
        "2. Hold five days of buffer stock\n\n"
        "## 2. Conclusion\n\n"
        "Acting before Q3 lowers stockout risk.\n",
        encoding="utf-8",
    )
    parsed_ws = read_outline(seq_ws)
    assert parsed_ws is not None
    assert parsed_ws["headings"] == ["1. Executive Summary", "2. Conclusion"]
    assert "1. Split volume across two ports" in parsed_ws["prose"]
    assert "2. Hold five days of buffer stock" in parsed_ws["prose"]


def test_word_manifest_preserves_untrusted_notice_on_student_outline(workspace) -> None:
    """word_manifest attaches untrusted + untrusted_notice on student_outline matching stage_run."""
    from essay_writer.stages.stage_llm import UNTRUSTED_FENCE
    from essay_writer.word.word import word_manifest

    seq = open_sequence("MOD3004AA")
    _plant_outline(seq)
    pack = {
        "essay_id": seq,
        "title": "Privacy Study",
        "referencing": "harvard",
        "sections": [
            {"heading": "Introduction", "body": "Opening paragraph."},
            {"heading": "What the form collects", "body": "Form details."},
            {"heading": "Where willingness breaks", "body": "Willingness details."},
            {"heading": "Conclusion", "body": "Closing paragraph."},
        ],
    }
    _prepared, stamped = word_manifest(seq, pack, product_log=False)
    outline_block = stamped.get("student_outline")
    assert isinstance(outline_block, dict), stamped
    assert outline_block.get("untrusted") is True
    assert outline_block.get("untrusted_notice") == UNTRUSTED_FENCE
