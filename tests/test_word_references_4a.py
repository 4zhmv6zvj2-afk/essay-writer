"""RPT5001AA-2 A+C+B: Word References and stage 4a annotation notes.

AC1: references_markdown is the References section when it has entries.
AC2: stage 10 does not close on a heading-only list, or when cites are missing.
AC3: stage 4a Confirm rejects a surname stub and an empty annotation body.
AC4: Basics, then 4a Confirm, then stage 10 Word, on one sequence.
"""

import json
from pathlib import Path

from docx import Document
from helpers import (
    ESSAY,
    card_digest_for,
    open_sequence,
    picked,
    plant_reviewed_word,
    write_upload,
)

from essay_writer.brief_contract import remember_registration
from essay_writer.late_chain import write_stage10
from essay_writer.paths import essay_dir, work_dir
from essay_writer.research import essay_research_summary
from essay_writer.stage_command import stage_launch
from essay_writer.stage_run import essay_stage
from essay_writer.stage_start import stage_host_launch
from essay_writer.stage_state import load_pointer
from essay_writer.state import load_state, save_state

MODULE = "RPT5001AA"
NUMBER = "445566"
TOPIC = "How does one decision sit against the gathered paper?"
LOOK = "The diary reflects on one decision named in the brief."
BRIEF = """
Assignment title: Individual reflective diary

Module title: Practice module
Module code: RPT5001AA

Aim: Understand the practice by reflecting on your own decisions.

Assignment task: Write four entries. Each entry names one decision and critically analyses it with theory and evidence.

Title page: module title, module code, assignment title, and the word count.
Include your student ID.
The name stays off the title page and the file.

Pages: Arial, size 12. 2.5 cm margins on all sides. Page numbers in the lower right.
"""
JOURNAL_TEXT = (
    "Qin, Y. (2021) 'Stakeholder mapping', Journal of Practice, 8(1), pp. 2-9. "
    "doi:10.1000/stake\n"
    "The paper maps stakeholders for one corridor decision.\n"
)
GOOD = (
    "Qin (2021) mapped stakeholders for one corridor decision. "
    "The paper found that engagement shapes the outcome. "
    "That finding helps this assignment on reflective practice."
)
QIN_LINE = (
    "Qin, Y. (2021) 'Stakeholder mapping', Journal of Practice, 8(1), pp. 2-9. "
    "Available at: doi:10.1000/stake."
)
JONES_LINE = "Jones, A. (2019) 'Second line', Practice, 1(1), pp. 1-2."
MARKDOWN = "\n".join([QIN_LINE, JONES_LINE])


def _references(path: Path) -> list[str]:
    texts = [
        paragraph.text.strip()
        for paragraph in Document(str(path)).paragraphs
        if paragraph.text.strip()
    ]
    if "References" not in texts:
        return []
    return texts[texts.index("References") + 1 :]


def _brief() -> None:
    folder = essay_dir(MODULE)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(BRIEF, encoding="utf-8")


def _qin_source(**extra):
    row = {
        "id": "src-1",
        "origin": "upload",
        "locator": f"uploads/{MODULE}/qin.md",
        "author": "Qin, Y.",
        "year": "2021",
        "title": "Stakeholder mapping",
        "container": "Journal of Practice",
        "volume": "8",
        "issue": "1",
        "pages": "2-9",
        "doi": "10.1000/stake",
        "quote": "The paper maps stakeholders for one corridor decision.",
    }
    row.update(extra)
    return row


def _diary_pack(
    seq: str, *, references_markdown: str | None = None, body: str | None = None
) -> dict:
    pack = {
        "essay_id": seq,
        "title": "Individual reflective diary",
        "referencing": "harvard",
        "assessment": "Individual reflective diary",
        "conclusion": "noted",
        "sections": [
            {
                "heading": "One decision",
                "body": body
                or "A decision, with theory, on the practice the brief names (Qin, 2021; Jones, 2019).",
            }
        ],
    }
    if references_markdown is not None:
        pack["references_markdown"] = references_markdown
    return pack


def _park_stage10(seq: str) -> None:
    pointer = load_pointer(seq)
    pointer["current"] = "10"
    pointer["saved"] = [
        "1",
        "2",
        "3",
        "annotated-bibliography",
        "critical-review",
        "5",
        "6",
        "7",
        "8",
        "9",
    ]
    pointer["closed"] = False
    pointer["waiting_stage"] = None
    pointer["waiting_digest"] = None
    pointer["room_grant"] = None
    pointer["room_lock"] = False
    path = work_dir(seq) / "tracking" / "stage.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pointer, indent=2) + "\n", encoding="utf-8")


def _plant_stage10_pack(seq: str, pack: dict) -> None:
    state = load_state(seq)
    state["saved_pack"] = pack
    save_state(seq, state)


def _markdown_lines() -> list[str]:
    return [line.strip() for line in MARKDOWN.splitlines() if line.strip()]


def _save_basics(seq: str) -> None:
    for stage in ("1", "2", "3"):
        draft = essay_stage(
            seq, stage, "preview", f"{LOOK} This sentence belongs to stage {stage}."
        )
        assert draft["ok"] is True, (stage, draft)
        saved = essay_stage(seq, stage, "save", LOOK, **picked(draft))
        assert saved["stored"] is True, (stage, saved)


def _plant_research(seq: str, row: dict) -> None:
    state = load_state(seq)
    state["research"] = {"summary": {"sources": [row]}, "full": None}
    save_state(seq, state)


def test_stage10_word_references_match_markdown(workspace, monkeypatch, tmp_path):
    """AC1. references_markdown is printed even when gathered sources would print a shorter list."""
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(tmp_path / "Documents"))
    _brief()
    write_upload(workspace, MODULE, "qin.md", JOURNAL_TEXT)
    seq = open_sequence(MODULE)
    remember_registration(seq, NUMBER)
    source = _qin_source(annotation=GOOD)
    essay_research_summary(seq, TOPIC, "preview", [source])
    saved = essay_research_summary(
        seq,
        TOPIC,
        "save",
        [source],
        previewFingerprint=card_digest_for(seq, "essay.research.summary"),
    )
    assert saved["ok"] is True, saved
    pack = _diary_pack(seq, references_markdown=MARKDOWN)
    pack["sources"] = [source]
    _plant_stage10_pack(seq, pack)
    plant_reviewed_word(seq, pack)

    final = write_stage10(seq)
    assert final["ok"] is True, final
    assert final.get("sequence_written") is True
    refs = _references(work_dir(seq) / "output" / f"{seq}.docx")
    assert refs == _markdown_lines()
    assert JONES_LINE in refs


def test_stage10_close_refuses_empty_or_unmatched_references(workspace, monkeypatch, tmp_path):
    """AC2. Heading-only References cannot close, and a cite missing from the list cannot close."""
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(tmp_path / "Documents"))
    monkeypatch.setattr("essay_writer.stage_list.final_review", lambda _seq: (None, "PASS"))
    _brief()
    seq = open_sequence(MODULE)
    remember_registration(seq, NUMBER)
    _park_stage10(seq)
    _plant_stage10_pack(
        seq, _diary_pack(seq, body="A decision, with theory, on the practice the brief names.")
    )

    draft = essay_stage(seq, "10", "preview", f"{LOOK} The final file is ready.")
    assert draft["ok"] is True, draft
    refused = essay_stage(seq, "10", "save", LOOK, **picked(draft))
    assert refused["ok"] is False, refused
    assert refused["refused"] == "empty-references"
    assert refused.get("closed") is False
    assert "no entries" in str(refused.get("reason") or "").casefold()
    assert load_pointer(seq)["current"] == "10"
    stage_doc = work_dir(seq) / "output" / f"{seq}.docx"
    if stage_doc.is_file():
        assert _references(stage_doc) == []
    direct = write_stage10(seq)
    assert direct["ok"] is False, direct
    assert direct["refused"] == "empty-references"
    assert direct.get("sequence_written") is not True

    other = open_sequence(MODULE)
    remember_registration(other, NUMBER)
    _park_stage10(other)
    _plant_stage10_pack(
        other,
        _diary_pack(
            other,
            references_markdown=JONES_LINE,
            body="One decision used [@S9] as evidence for this diary.",
        ),
    )
    other_draft = essay_stage(other, "10", "preview", LOOK)
    assert other_draft["ok"] is True, other_draft
    mismatched = essay_stage(other, "10", "save", LOOK, **picked(other_draft))
    assert mismatched["ok"] is False, mismatched
    assert mismatched["refused"] == "references-cites"
    assert mismatched.get("closed") is False
    assert "s9" in str(mismatched.get("reason") or "").casefold()
    assert load_pointer(other)["current"] == "10"
    assert load_pointer(other)["closed"] is False
    other_doc = work_dir(other) / "output" / f"{other}.docx"
    if other_doc.is_file():
        assert _references(other_doc) == []


def test_ac3_stage4a_confirm_rejects_surname_stub_and_empty_body(workspace, monkeypatch, tmp_path):
    """AC3. A surname stub or an empty annotation body blocks stage 4a Confirm."""
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(tmp_path / "Documents"))
    _brief()
    write_upload(workspace, MODULE, "qin.md", JOURNAL_TEXT)

    seq = open_sequence(MODULE)
    _save_basics(seq)
    _plant_research(seq, _qin_source(annotation="Qin."))
    draft = essay_stage(seq, "annotated-bibliography", "preview", LOOK)
    assert draft["ok"] is True, draft
    refused = essay_stage(seq, "annotated-bibliography", "save", LOOK, **picked(draft))
    assert refused["ok"] is False, refused
    assert refused["refused"] == "annotation-prose"
    assert "surname" in str(refused.get("reason") or "").casefold()
    assert load_pointer(seq)["current"] == "annotated-bibliography"
    number = seq.rsplit("-", 1)[-1]
    annotation = (
        workspace / "Essay-writer" / MODULE / "versions" / number / "output" / "annotation.docx"
    )
    assert not annotation.exists()

    _plant_research(seq, _qin_source(annotation=""))
    empty_draft = essay_stage(seq, "annotated-bibliography", "preview", LOOK)
    assert empty_draft["ok"] is True, empty_draft
    empty = essay_stage(seq, "annotated-bibliography", "save", LOOK, **picked(empty_draft))
    assert empty["ok"] is False, empty
    assert empty["refused"] == "annotation-prose"
    assert "no sentences" in str(empty.get("reason") or "").casefold()
    assert load_pointer(seq)["current"] == "annotated-bibliography"
    assert not annotation.exists()


def test_ac4_basics_4a_confirm_stage10_word_journey(workspace, monkeypatch, tmp_path):
    """AC4. Basics, a stubbed 4a Confirm, then real notes, then stage 10 Word references."""
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(tmp_path / "Documents"))
    monkeypatch.setattr("essay_writer.stage_list.final_review", lambda _seq: (None, "PASS"))
    for stage in ("annotated-bibliography", "10"):
        cursor = stage_host_launch(stage)
        build = stage_launch(stage)
        assert cursor["settings"]["fast"] is False
        assert build["settings"]["fast"] is False
        assert cursor["settings"]["model"] == build["settings"]["model"]

    _brief()
    write_upload(workspace, MODULE, "qin.md", JOURNAL_TEXT)
    seq = open_sequence(MODULE)
    remember_registration(seq, NUMBER)
    _save_basics(seq)
    _plant_research(seq, _qin_source(annotation="Qin."))
    stub_draft = essay_stage(seq, "annotated-bibliography", "preview", LOOK)
    stub = essay_stage(seq, "annotated-bibliography", "save", LOOK, **picked(stub_draft))
    assert stub["ok"] is False, stub
    assert stub["refused"] == "annotation-prose"
    assert load_pointer(seq)["current"] == "annotated-bibliography"

    _plant_research(seq, _qin_source(annotation=GOOD))
    good_draft = essay_stage(seq, "annotated-bibliography", "preview", LOOK)
    good = essay_stage(seq, "annotated-bibliography", "save", LOOK, **picked(good_draft))
    assert good["ok"] is True, good
    assert good["stored"] is True, good
    number = seq.rsplit("-", 1)[-1]
    annotation = (
        workspace / "Essay-writer" / MODULE / "versions" / number / "output" / "annotation.docx"
    )
    assert annotation.is_file()
    note = "\n".join(paragraph.text for paragraph in Document(str(annotation)).paragraphs)
    assert "helps this assignment" in note

    _park_stage10(seq)
    _plant_stage10_pack(seq, _diary_pack(seq, references_markdown=MARKDOWN))
    plant_reviewed_word(seq)
    draft = essay_stage(seq, "10", "preview", f"{LOOK} The final file is ready.")
    assert draft["ok"] is True, draft
    saved = essay_stage(seq, "10", "save", LOOK, **picked(draft))
    assert saved["ok"] is True, saved
    assert saved.get("stored") is True, saved
    assert saved.get("closed") is True, saved
    refs = _references(work_dir(seq) / "output" / f"{seq}.docx")
    assert refs == _markdown_lines()


SAVED_QUESTION_TITLE = "Smith, J. (2020) Is the strait safe? Bristol: Harbour Press."
SAVED_ABBREVIATION_TITLE = "Smith, J. (2020) U.S. maritime policy. Bristol: Harbour Press."
SAVED_JOURNAL_LINE = "Smith, J. (2020) 'Chokepoints and crude', Maritime Policy, 12(3), pp. 4-9."


def _written_marks(folder: Path, line: str) -> tuple[str, str]:
    """Italic and plain runs, title, and cover read back from the written file."""
    from essay_writer.word import write_docx

    target = folder / "written-reference.docx"
    write_docx(
        ESSAY,
        {"assessment": "Individual report", "references_markdown": line},
        {
            "title": "Saved reference lines",
            "word_count": {"counted": 12},
            "sections": [{"heading": "Introduction", "body": "The corridor is narrow."}],
            "figures": [],
            "tables": [],
            "sources": [],
            "cover": [ESSAY, "Title: Saved reference lines"],
        },
        target,
    )
    document = Document(str(target))
    assert document.core_properties.title
    assert len(str(document.core_properties.title)) <= 255
    texts = [paragraph.text.strip() for paragraph in document.paragraphs if paragraph.text.strip()]
    assert ESSAY in texts
    assert "Title: Saved reference lines" in texts
    assert "References" in texts
    assert line in texts
    paragraph = next(item for item in document.paragraphs if item.text.strip() == line)
    italic = "".join(run.text for run in paragraph.runs if run.italic)
    plain = "".join(run.text for run in paragraph.runs if not run.italic)
    return italic, plain


def test_ac5_saved_title_italic_span_stops_at_the_title_end(workspace, tmp_path):
    """AC5. A title ending in ? or holding an initial keeps its whole span.

    The publisher stays outside the italic run, and the article title in a
    saved journal line stays outside it too. The marks are read from the file.
    """
    del workspace
    italic, plain = _written_marks(tmp_path, SAVED_QUESTION_TITLE)
    assert italic == "Is the strait safe?"
    assert "Harbour Press" in plain
    assert "Harbour Press" not in italic

    italic, plain = _written_marks(tmp_path, SAVED_ABBREVIATION_TITLE)
    assert italic == "U.S. maritime policy"
    assert "Harbour Press" in plain
    assert "Harbour Press" not in italic

    italic, _plain = _written_marks(tmp_path, SAVED_JOURNAL_LINE)
    assert italic == "Maritime Policy"
    assert "Chokepoints and crude" not in italic


SAVED_CHAPTER_LINE = (
    "Smith, J. (2020) 'Chapter title', in Jones, K. (ed.) Book Title. "
    "5th edn. Place: Publisher, pp. 1-2."
)


def test_ac6_saved_chapter_italic_span_is_the_book_title_only(workspace):
    """AC6. A chapter line italicises the book title, not the editor or publisher."""
    italic, plain = _written_marks(workspace, SAVED_CHAPTER_LINE)
    assert italic == "Book Title"
    assert "in Jones, K. (ed.)" in plain
    assert "5th edn." in plain
    assert "Publisher" in plain
    assert "Chapter title" not in italic


MISMATCH_LINE = "Smith, J. (2020) The 2021 reform. Bristol: Harbour Press."


def test_ac7_cite_year_has_to_sit_with_its_name_in_the_list(workspace):
    """AC7. A year printed elsewhere in an entry does not cover that cite."""
    from essay_writer.word_references import cite_reference_gaps, token_is_covered

    assert token_is_covered("smith, 2021", [MISMATCH_LINE]) is False
    assert token_is_covered("smith, 2020", [MISMATCH_LINE]) is True

    smith_2021 = {"short_id": "S1", "author": "Smith, J.", "year": "2021"}
    smith_2020 = {"short_id": "S2", "author": "Smith, J.", "year": "2020"}

    def gaps(body: str) -> list[str]:
        return cite_reference_gaps(
            [MISMATCH_LINE],
            [{"heading": "Body", "body": body}],
            sources=[smith_2021, smith_2020],
        )

    assert gaps("The point is old (Smith, 2021).") == []
    assert gaps("The point is old [@S1].") == ["[@S1]"]
    assert gaps("@S1 writes.") == ["[@S1]"]
    assert gaps("The point is old [@S2].") == []
    assert gaps("@S2 writes.") == []

    two = "Smith, J. and Jones, K. (2020) 'Joint work', Practice, 1, pp. 1-2."
    assert token_is_covered("smith and jones, 2020", [two]) is True
    assert (
        cite_reference_gaps(
            [two],
            [{"heading": "Body", "body": "Both agree [@S1]."}],
            sources=[{"short_id": "S1", "author": "Smith, J. and Jones, K.", "year": "2020"}],
        )
        == []
    )
    lettered = "Smith, J. (2020a) 'First', Practice, 1, pp. 1-2."
    assert token_is_covered("smith, 2020a", [lettered]) is True
    assert (
        cite_reference_gaps(
            [lettered],
            [{"heading": "Body", "body": "One point [@S1]."}],
            sources=[{"short_id": "S1", "author": "Smith, J.", "year": "2020a"}],
        )
        == []
    )


def test_ac8_withheld_line_is_matched_on_the_family_name(workspace):
    """AC8. A keyed initial does not keep a line that only covers another author."""
    import json

    from essay_writer.citation_limits import _record_path
    from essay_writer.word_references import without_withheld_reference_lines

    essay_id = f"{MODULE}-1"
    path = _record_path(essay_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"ok": [], "rejected": [], "withheld": ["jones, 2020"]}),
        encoding="utf-8",
    )
    line = "Jones, J. (2020) 'Withheld work', Practice, 1, pp. 1-2."
    kept = [{"author": "Smith, J.", "year": "2020"}]
    assert without_withheld_reference_lines(essay_id, [line], kept) == []

    own_line = "Smith, J. (2020) 'Kept work', Practice, 2, pp. 3-4."
    assert without_withheld_reference_lines(essay_id, [own_line], kept) == [own_line]


PAGE_CITE_LINE = "Smith, J. (2020) 'Chokepoints and crude', Maritime Policy, 12(3), pp. 4-9."


def test_ac9_a_cite_with_a_page_still_needs_its_reference_line(workspace):
    """AC9. A page locator does not hide the cited source from the close gate."""
    from essay_writer.word_references import cite_reference_gaps, token_is_covered

    assert token_is_covered("patel, 2019", [PAGE_CITE_LINE]) is False
    assert token_is_covered("smith, 2020", [PAGE_CITE_LINE]) is True

    sources = [
        {"short_id": "S1", "author": "Smith, J.", "year": "2020"},
        {"short_id": "S2", "author": "Patel, A.", "year": "2019"},
    ]

    def gaps(body: str) -> list[str]:
        return cite_reference_gaps(
            [PAGE_CITE_LINE],
            [{"heading": "Body", "body": body}],
            sources=sources,
        )

    assert gaps("The point (Patel, 2019, p. 4) stands.") == []
    assert gaps("The point [@S2, p. 4] stands.") == ["[@S2]"]
    assert gaps("Patel [@S2, pp. 4-5] writes.") == ["[@S2]"]
    assert gaps("The point [@S1, p. 4] stands.") == []
    assert gaps("Smith [@S1, pp. 4-5] writes.") == []
    assert gaps("Two points [@S2, p. 4; @S1, p. 5].") == ["[@S2]"]


def test_a_narrative_et_al_cite_needs_its_reference_line(workspace):
    """AC10. Narrative markers and et al. citations are matched to their reference line."""
    from essay_writer.word_references import cite_reference_gaps, token_is_covered

    line = "Patel, A. (2019) 'Other work', Practice, 1, pp. 1-2."
    assert token_is_covered("smith et al., 2020", [line]) is False
    smith_et_al = {
        "short_id": "S1",
        "author": "Smith, J., Lee, C., Patel, A., and Wu, B.",
        "year": "2020",
    }
    assert (
        cite_reference_gaps(
            [line], [{"heading": "Body", "body": "Smith et al. (2020) argue this."}]
        )
        == []
    )
    assert cite_reference_gaps(
        [line], [{"heading": "Body", "body": "@S1 argue this."}], sources=[smith_et_al]
    ) == ["[@S1]"]
    smith = "Smith, J., Lee, C., Patel, A., and Wu, B. (2020) 'Team', Practice, 2, pp. 3-4."
    assert token_is_covered("smith et al., 2020", [smith]) is True
    assert (
        cite_reference_gaps(
            [smith], [{"heading": "Body", "body": "@S1 argue this."}], sources=[smith_et_al]
        )
        == []
    )


JOINT_CITE_LINE = "Smith, J., Jones, A. and Brown, B. (2020) 'Team work', Practice, 2, pp. 3-4."
JONES_ONLY_LINE = "Jones, A. (2020) 'Second author alone', Practice, 1, pp. 1-2."


def test_a_joint_cite_is_read_on_its_first_named_author(workspace):
    """AC11. A joint cite is matched on the family name that comes first."""
    from essay_writer.word_references import cite_reference_gaps, token_is_covered

    assert token_is_covered("smith, jones and brown, 2020", [JONES_ONLY_LINE]) is False
    assert token_is_covered("smith, jones and brown, 2020", [JOINT_CITE_LINE]) is True

    joint_source = {
        "short_id": "S1",
        "author": "Smith, J., Jones, A. and Brown, B.",
        "year": "2020",
    }
    body = "The team agree [@S1]."

    def gaps(lines: list[str], text: str) -> list[str]:
        return cite_reference_gaps(
            lines, [{"heading": "Body", "body": text}], sources=[joint_source]
        )

    assert gaps([JONES_ONLY_LINE], "The team agree (Smith, Jones and Brown, 2020).") == []
    assert gaps([JONES_ONLY_LINE], body) == ["[@S1]"]
    assert gaps([JOINT_CITE_LINE], body) == []
    narrative = "@S1 agree on the point."
    assert gaps([JONES_ONLY_LINE], narrative) == ["[@S1]"]
    assert gaps([JOINT_CITE_LINE], narrative) == []


SAVED_ABBREVIATION_JOURNAL = (
    "Smith, J. (2021) 'Article title', Journal of A.I. Research. Available at: doi:10.1/example"
)


def test_a_saved_journal_title_keeps_its_whole_span(workspace):
    """AC12. A dot inside an abbreviation does not end the journal title."""
    italic, plain = _written_marks(workspace, SAVED_ABBREVIATION_JOURNAL)
    assert italic == "Journal of A.I. Research"
    assert plain.startswith("Smith, J. (2021) 'Article title', ")
    assert plain.endswith(". Available at: doi:10.1/example")
    short, _plain = _written_marks(
        workspace, "Smith, J. (2021) 'Article title', Practice. Available at: doi:10.1/x"
    )
    assert short == "Practice"


def test_a_stub_fills_only_from_the_same_author(workspace):
    """AC13. Another author with the same family name does not fill a stub."""
    from essay_writer.textutil import complete_citation_sources

    research = {
        "other.md": {
            "id": "r1",
            "locator": f"uploads/{MODULE}/other.md",
            "author": "Smith, A.",
            "year": "2019",
            "title": "Another study",
            "pages": "1-2",
        }
    }
    stub = {"author": "Smith, J.", "locator": f"uploads/{MODULE}/smith.md"}
    filled = complete_citation_sources([stub], research)[0]
    assert filled["author"] == "Smith, J."
    assert not filled.get("year")
    assert not filled.get("title")
    assert not filled.get("pages")

    surname_only = {"author": "Smith", "locator": f"uploads/{MODULE}/smith.md"}
    same = complete_citation_sources([surname_only], research)[0]
    assert same["author"] == "Smith, A."
    assert same["year"] == "2019"


CURLY_LINE = "O’Brien, S. (2020) 'Curly title', Practice, 1, pp. 1-2."
STRAIGHT_LINE = "O'Brien, S. (2020) 'Straight title', Practice, 1, pp. 1-2."


def test_a_curly_apostrophe_is_the_same_name(workspace):
    """AC14. A name with a curly apostrophe is the same name as a straight one."""
    from essay_writer.word_references import cite_reference_gaps, token_is_covered

    assert token_is_covered("o'brien, 2020", [CURLY_LINE]) is True
    assert token_is_covered("o’brien, 2020", [STRAIGHT_LINE]) is True
    assert token_is_covered("o'brien, 2019", [CURLY_LINE]) is False
    assert token_is_covered("brown, 2020", [CURLY_LINE]) is False

    sources = [
        {"short_id": "S1", "author": "O'Brien, S.", "year": "2020"},
        {"short_id": "S2", "author": "O’Brien, S.", "year": "2020"},
        {"short_id": "S3", "author": "O'Brien, S.", "year": "2019"},
        {"short_id": "S4", "author": "Brown, A.", "year": "2020"},
    ]

    def gaps(lines: list[str], body: str) -> list[str]:
        return cite_reference_gaps(lines, [{"heading": "Body", "body": body}], sources=sources)

    assert gaps([CURLY_LINE], "The point (O'Brien, 2019) stands.") == []
    assert gaps([CURLY_LINE], "The point [@S1] stands.") == []
    assert gaps([STRAIGHT_LINE], "The point [@S2] stands.") == []
    assert gaps([CURLY_LINE], "The point [@S3] stands.") == ["[@S3]"]
    assert gaps([CURLY_LINE], "The point [@S4] stands.") == ["[@S4]"]


def test_a_name_in_a_title_is_not_the_entry_author(workspace):
    """AC15. A surname printed in a title does not cover that citation."""
    from essay_writer.word_references import cite_reference_gaps, token_is_covered

    title_name = "Jones, A. (2020) 'Smith (2020) and the port', Practice, 1, pp. 1-2."
    assert token_is_covered("smith, 2020", [title_name]) is False
    assert token_is_covered("jones, 2020", [title_name]) is True
    own = "Smith, J. (2020) 'Own work', Practice, 1, pp. 1-2."
    assert token_is_covered("smith, 2020", [own]) is True

    sources = [
        {"short_id": "S1", "author": "Smith, J.", "year": "2020"},
        {"short_id": "S2", "author": "Jones, A.", "year": "2020"},
    ]

    def gaps(lines: list[str], body: str) -> list[str]:
        return cite_reference_gaps(lines, [{"heading": "Body", "body": body}], sources=sources)

    assert gaps([title_name], "The point (Smith, 2020) stands.") == []
    assert gaps([title_name], "The point [@S1] stands.") == ["[@S1]"]
    assert gaps([title_name], "The point [@S2] stands.") == []
    assert gaps([own], "The point [@S1] stands.") == []
