"""Gathered in-text citations stay when a readable first draft is saved.

The acceptance ids for this file live in the docstrings below. Each id is seated
once, on the test that proves it. They are not parametrize labels.
"""

from __future__ import annotations

import inspect
from pathlib import Path

from docx import Document
from helpers import docx_citation_fields, open_sequence, picked, write_proof
from test_student_plain_close import _assert_plain, _close_pack, _final_file
from test_word_references_4a import JONES_LINE, MODULE, QIN_LINE, _plant_stage10_pack

from essay_writer import __version__
from essay_writer.build_office import stage_launch
from essay_writer.cite_fit import apply_body_cites, carry_subject_gap, load_record
from essay_writer.cursor_office import cursor_stage_launch
from essay_writer.dig import _save_lookup_abstracts, _save_lookup_pdfs
from essay_writer.gates import essay_gates
from essay_writer.late_chain import write_stage10
from essay_writer.paths import module_code, uploads_dir, work_dir
from essay_writer.review import PERSON_BLOCK, essay_review, writer_clears_left
from essay_writer.specialists.writer import UNREADABLE_DRAFT, first_draft_unreadable
from essay_writer.stage_note import _note_look
from essay_writer.stage_run import essay_stage
from essay_writer.state import load_state, save_state
from essay_writer.textutil import in_text_forms, token_allowed
from essay_writer.word_references import stage10_reference_block
from essay_writer.writer_markers import has_markers
from essay_writer.writing_basics import STAGE_ORDER

REPO = Path(__file__).resolve().parents[1]
HYPHEN = "\u2010"
NO_CITATIONS = "The opened Word file has no citations. Nothing was recorded."
EMPTY_REFERENCES = (
    "The References section has no entries. Add reference lines before this step can close."
)
QUOTE = "The opened file records a measured change in night passages for this lane."
DRAFT = (
    "Closure advice for Glasswater night traffic was not taken, and the lane stayed outside the marked limit "
    "(Alden and Marlow, 2012). Passage limits had cut night traffic by the middle of the decade "
    "(Pell, O'Keefe and Marlow, 2006). Large barge effort inside the Lantern Lane fell sharply "
    "(Keel and others, 2013). A lower passage can resemble a closed lane over the medium term "
    "(Lumen and others, 2021). The lantern lane closed and later reopened "
    "(Pell-Marlow and others, 2010). A paper outside the gathered set is not used (Nobody, 1999)."
)
KEPT = (
    "(Alden and Marlow, 2012)",
    "(Pell, O'Keefe and Marlow, 2006)",
    "(Keel et al., 2013)",
    "(Lumen et al., 2021)",
    f"(Pell{HYPHEN}Marlow and Quinn, 2010)",
)
MARKER_DRAFT = (
    "Closure advice for Glasswater night traffic was not taken, and the lane stayed outside the marked limit "
    "[@S1]. Passage limits had cut night traffic by the middle of the decade "
    "[@S2]. Large barge effort inside the Lantern Lane fell sharply "
    "[@S3]. A lower passage can resemble a closed lane over the medium term "
    "[@S4]. The lantern lane closed and later reopened [@S5]."
)
MARKER_KEPT = ("[@S1]", "[@S2]", "[@S3]", "[@S4]", "[@S5]")


def _docx_text(path: Path) -> str:
    return "\n".join(paragraph.text for paragraph in Document(str(path)).paragraphs)


def _authors() -> dict[str, tuple[str, str]]:
    return {
        "alden": ("Alden, R. and Marlow, M.", "2012"),
        "pell": ("Nia Pell and Ciaran O'Keefe and Clive Marlow", "2006"),
        "keel": (
            "Douglas Keel and Tobias Binder and Florian Ash and Alex Quinn",
            "2013",
        ),
        "lumen": (
            "Vanessa Lumen and Florian Ash and Alexandros Quinn and Tobias Binder",
            "2021",
        ),
        "pellmarlow": (f"Mark Pell{HYPHEN}Marlow and Richard Quinn", "2010"),
    }


def _source(seq: str, ident: str, author: str, year: str) -> dict[str, str]:
    module = module_code(seq)
    return {
        "id": ident,
        "author": author,
        "year": year,
        "title": ident,
        "locator": f"uploads/{module}/{ident}.md",
        "quote": QUOTE,
        "origin": "upload",
    }


def _plant(seq: str) -> list[dict[str, str]]:
    rows = [_source(seq, ident, author, year) for ident, (author, year) in _authors().items()]
    state = load_state(seq)
    state["research"] = {"summary": {"sources": rows}, "full": None}
    save_state(seq, state)
    return rows


def _walk(seq: str) -> None:
    for stage in STAGE_ORDER:
        if stage == "5":
            return
        look = f"Saved from the brief. This sentence belongs to stage {stage}."
        draft = essay_stage(seq, stage, "draft", look)
        assert draft["ok"] is True, (stage, draft)
        saved = essay_stage(seq, stage, "confirm", look, **picked(draft))
        assert saved["stored"] is True, (stage, saved)


def _save_draft() -> tuple[str, str, dict]:
    seq = open_sequence()
    _plant(seq)
    _walk(seq)
    refused = essay_stage(seq, "5", "draft", DRAFT)
    assert refused["ok"] is False, refused
    assert refused["refused"] == "author-year"
    assert refused["stored"] is False

    saved = essay_stage(seq, "5", "draft", MARKER_DRAFT)
    assert saved["ok"] is True, saved
    assert saved["stored"] is True, saved
    look = _note_look(seq, "5") or ""
    assert look.strip()
    return seq, look, saved


def _word_path(seq: str) -> Path:
    return work_dir(seq) / "output" / f"{seq}.docx"


def _pass_writes_word(seq: str) -> dict:
    assert writer_clears_left() == 0
    refused = essay_review(seq, "6", "PASS", "confirm", seat="writer")
    assert refused["ok"] is False, refused
    assert refused["reason"] == PERSON_BLOCK
    assert refused["stored"] is not True
    assert not _word_path(seq).is_file()
    waiting = essay_review(seq, "6", "PASS", "draft")
    assert waiting["ok"] is True, waiting
    assert waiting["stored"] is not True
    assert not _word_path(seq).is_file()
    stored = essay_review(seq, "6", "PASS", "confirm")
    assert stored["stored"] is True, stored
    assert stored["seat"] == "reviewer"
    written = stored.get("first_draft_word")
    assert isinstance(written, dict) and written.get("wrote") is True, stored
    assert _word_path(seq).is_file()
    return stored


def _citation_gate(seq: str, body: str, sources: list[dict[str, str]]) -> dict:
    report = essay_gates(
        seq,
        {"essay_id": seq, "genre": "essay", "conclusion": "open", "sources": sources},
        body=body,
    )
    for item in report["gates"]:
        if item["name"] == "citations":
            return item
    raise AssertionError("citations")


def test_gathered_citations_remain_in_the_stored_draft(workspace):
    """AC-cite-keep-1: Stage 5 keeps gathered in-text citations in the stored draft."""
    seq, look, saved = _save_draft()
    assert "[@S1]" in look
    assert "[@S2]" in look
    assert "closure advice for glasswater night traffic" in look.casefold()
    withheld = set(load_record(seq)["withheld"])
    assert "alden and marlow, 2012" not in withheld
    assert "pell, o'keefe and marlow, 2006" not in withheld
    held = {item["token"] for item in saved.get("cite_held") or []}
    assert "alden and marlow, 2012" not in held
    assert "pell, o'keefe and marlow, 2006" not in held
    fitted = apply_body_cites(seq, "5", DRAFT)
    assert "(Alden and Marlow, 2012)" in fitted["text"]
    assert "(Pell, O'Keefe and Marlow, 2006)" in fitted["text"]
    write_proof("cite-keep-stored-draft.txt", look + "\n")
    assert workspace is not None


def test_multi_author_and_lists_remain_after_the_save(workspace):
    """AC-cite-keep-2: Multi-author and lists, including and others, remain after the save."""
    alden_forms = in_text_forms("Alden, R. and Marlow, M.", "2012")
    display_forms = in_text_forms("Rainer Alden and Martin Marlow", "2012")
    keel_forms = in_text_forms(
        "Douglas Keel and Tobias Binder and Florian Ash and Alex Quinn",
        "2013",
    )
    assert token_allowed("alden and marlow, 2012", alden_forms)
    assert token_allowed("alden and marlow, 2012", display_forms)
    assert token_allowed("keel and others, 2013", keel_forms)
    assert token_allowed("keel et al., 2013", keel_forms)
    assert token_allowed("smith and jones, 2020", {"smith, 2020", "jones, 2020"})
    assert token_allowed("smith and jones, 2020", in_text_forms("Smith, J.", "2020")) is False

    seq, look, _saved = _save_draft()
    for citation in MARKER_KEPT:
        assert citation in look
    fitted = apply_body_cites(seq, "5", DRAFT)
    for citation in KEPT:
        assert citation in fitted["text"]
    withheld = set(load_record(seq)["withheld"])
    for token in (
        "alden and marlow, 2012",
        "pell, o'keefe and marlow, 2006",
        "keel and others, 2013",
        "lumen and others, 2021",
        "pell-marlow and others, 2010",
    ):
        assert token not in withheld
    write_proof("cite-keep-multi-author-draft.txt", look + "\n")
    assert workspace is not None


def test_reviewer_pass_writes_the_first_draft_word_with_citations(workspace):
    """AC-cite-keep-3: After a reviewer pass, the first-draft Word file still has the citations."""
    seq, look, _saved = _save_draft()
    stored = _pass_writes_word(seq)
    text = _docx_text(_word_path(seq))
    for citation in MARKER_KEPT:
        assert citation in look
        assert citation not in text
    for rendered in KEPT:
        assert rendered in text
    fields = docx_citation_fields(_word_path(seq))
    assert [sid for field in fields for sid, _page in field["items"]] == [
        "alden",
        "pell",
        "keel",
        "lumen",
        "pellmarlow",
    ]
    assert [field["visible"] for field in fields] == list(KEPT)
    assert "Nobody" not in text
    assert (
        stored.get("next") == "The first-draft Word file is saved from the draft that was reviewed."
    )
    write_proof("cite-keep-word-extract.txt", text + "\n")
    write_proof("cite-keep-first-draft.docx", _word_path(seq).read_bytes())
    assert workspace is not None


def test_stage9_does_not_refuse_a_file_that_kept_its_citations(workspace):
    """AC-cite-keep-4: Stage 9 review does not refuse a first-draft Word file that kept its citations."""
    seq, _look, _saved = _save_draft()
    _pass_writes_word(seq)
    opened = _docx_text(_word_path(seq))
    assert not has_markers(opened)
    for rendered in KEPT:
        assert rendered in opened
    fields = docx_citation_fields(_word_path(seq))
    marker_ids = [sid for field in fields for sid, _page in field["items"]]
    assert marker_ids == ["alden", "pell", "keel", "lumen", "pellmarlow"]
    review = essay_review(seq, "9", "PASS", "draft")
    assert review.get("reason") != NO_CITATIONS
    assert review["ok"] is True, review
    stored = essay_review(seq, "9", "PASS", "confirm")
    assert stored.get("reason") != NO_CITATIONS
    assert stored["ok"] is True, stored
    assert stored["stored"] is True, stored
    payload = (
        f"ok: {review['ok']}\n"
        f"stored_draft: {review.get('stored')}\n"
        f"confirm_ok: {stored['ok']}\n"
        f"confirm_stored: {stored.get('stored')}\n"
        f"reason: {review.get('reason')}\n"
        f"citations: {', '.join(marker_ids)}\n"
    )
    write_proof("cite-keep-review.txt", payload)
    assert workspace is not None


def test_ungathered_hyphen_and_missing_references_still_hold(workspace):
    """AC-cite-keep-5: An ungathered citation is refused, a missing reference line is refused, and a hyphen still matches."""
    seq, look, _saved = _save_draft()
    assert "Nobody" not in look
    assert "[@S5]" in look
    fresh = open_sequence("MOD1005AA")
    _plant(fresh)
    _walk(fresh)
    unknown = essay_stage(
        fresh, "5", "draft", MARKER_DRAFT + " A paper outside the gathered set is not used [@S99]."
    )
    assert unknown["ok"] is False, unknown
    assert unknown["refused"] == "source-marker"

    fitted = apply_body_cites(seq, "5", DRAFT)
    assert "(Nobody, 1999)" in fitted["text"]
    assert f"(Pell{HYPHEN}Marlow and Quinn, 2010)" in fitted["text"]
    assert "(Pell-Marlow and others, 2010)" not in fitted["text"]
    assert HYPHEN in fitted["text"]
    assert HYPHEN in _authors()["pellmarlow"][0]
    held = {item["token"]: item["reason"] for item in fitted["held"]}
    assert held == {}
    assert "nobody, 1999" not in load_record(seq)["withheld"]
    marker_miss = apply_body_cites(
        seq, "5", MARKER_DRAFT + " A paper outside the gathered set is not used [@S99]."
    )
    marker_held = {item["token"]: item["reason"] for item in marker_miss["held"]}
    assert marker_held["s99"] == "claim-fit"
    assert "s99" in load_record(seq)["withheld"]
    rows = [
        dict(_source(seq, ident, author, year), short_id=f"S{index}")
        for index, (ident, (author, year)) in enumerate(_authors().items(), start=1)
    ]
    missing = _citation_gate(seq, "A paper outside the gathered set is not used [@S99].", rows)
    assert missing["passed"] is False
    assert "@S99" in missing["reason"]
    kept = _citation_gate(seq, MARKER_DRAFT, rows)
    assert kept["passed"] is True, kept
    hyphen_name = f"Pell{HYPHEN}Marlow"
    reference = (
        f"{hyphen_name}, M. and Quinn, R. (2010) 'Lane recovery', Harbour Journal, 1(1), pp. 1-9."
    )
    assert (
        stage10_reference_block(
            [],
            {"references_markdown": reference},
            [
                {
                    "heading": "Findings",
                    "body": "The lantern lane closed and later reopened (Pell-Marlow and others, 2010).",
                }
            ],
        )
        is None
    )
    empty = stage10_reference_block(
        [],
        {},
        [
            {
                "heading": "Findings",
                "body": "The lantern lane closed and later reopened (Pell-Marlow and others, 2010).",
            }
        ],
    )
    assert empty is not None
    assert empty["reason"] == EMPTY_REFERENCES

    diary = open_sequence(MODULE)
    body = "One decision used (Qin, 2021) as evidence for this diary."
    pack = _close_pack(diary, references=QIN_LINE, body=body)
    written = write_stage10(diary)
    assert written["ok"] is True, written
    path = _final_file(diary)
    before = path.read_bytes()
    working = work_dir(diary) / "output" / f"{diary}.docx"
    working_before = working.read_bytes()
    pack["sections"][0]["body"] = "One decision used [@S99] and the list has no such line."
    pack["references_markdown"] = JONES_LINE
    _plant_stage10_pack(diary, pack)
    refused = write_stage10(diary)
    assert refused["ok"] is False, refused
    assert refused["refused"] == "references-cites"
    assert "s99" in str(refused.get("reason") or "").casefold()
    assert path.read_bytes() == before
    assert working.read_bytes() == working_before
    assert workspace is not None


def test_an_unreadable_draft_still_does_not_write_a_word_file(workspace):
    """AC-cite-keep-6: An unreadable first draft, including a missing-author sentence, is refused."""
    bare = "Burg (2007) compares climate pressure with a local development scenario."
    assert first_draft_unreadable(bare) is None
    seq = open_sequence()
    _plant(seq)
    _walk(seq)
    held = essay_stage(seq, "5", "draft", bare)
    assert held["ok"] is False, held
    assert held["refused"] == "author-year"
    assert held["stored"] is False
    assert held["advanced"] is False
    assert not _word_path(seq).is_file()
    fitted = apply_body_cites(seq, "5", bare)
    assert fitted["text"] == bare
    assert fitted["subject_gap"] is False
    assert (
        first_draft_unreadable(carry_subject_gap(fitted["text"], True))["reason"]
        == UNREADABLE_DRAFT
    )
    broken = "compares the stock after the author name was removed from this sentence."
    assert first_draft_unreadable(broken) is not None
    again = essay_stage(seq, "5", "draft", broken)
    assert again["ok"] is False, again
    assert again["reason"] == UNREADABLE_DRAFT
    assert not _word_path(seq).is_file()
    assert workspace is not None


def test_student_files_stay_plain_and_lookup_fields_stay(workspace):
    """AC-cite-keep-7: Student-facing Word files stay plain, and official look-up fields stay."""
    seq, _look, _saved = _save_draft()
    stored = _pass_writes_word(seq)
    text = _docx_text(_word_path(seq))
    assert "Critical note" not in text
    assert "Critical note" not in str(stored.get("next") or "")
    _assert_plain(text, str(stored.get("next") or ""), str(stored.get("findings") or ""))
    lines = [line for line in text.splitlines() if line.strip()]
    assert lines[0].startswith("Counted words:")
    first = next(
        line for line in lines if line.startswith("Closure advice for Glasswater night traffic")
    )
    assert "(Alden and Marlow, 2012)" in first
    assert "[@S1]" not in first
    fields = docx_citation_fields(_word_path(seq))
    assert fields[0]["items"] == [("alden", "")]
    assert fields[0]["visible"] == "(Alden and Marlow, 2012)"
    write_proof("cite-keep-word-first-line.txt", first + "\n")

    pdf_rows = _save_lookup_pdfs(
        {
            "openalex": {
                "hits": [
                    {
                        "doi": "10.1000/kept-pdf",
                        "authors": ["Ada Lovelace"],
                        "year": "2019",
                        "title": "Corridor capacity under a named constraint",
                    }
                ]
            }
        },
        [{"path": "uploads/MOD1004AA/kept.pdf", "doi": "10.1000/kept-pdf"}],
    )
    kept = pdf_rows[0]
    assert kept["author"] == "Ada Lovelace"
    assert kept["year"] == "2019"
    assert kept["title"] == "Corridor capacity under a named constraint"
    assert kept["doi"] == "10.1000/kept-pdf"
    assert kept["field_sources"]["author"] == "lookup"
    abstract_rows = _save_lookup_abstracts(
        seq,
        {
            "openalex": {
                "hits": [
                    {
                        "doi": "10.1000/kept-abs",
                        "authors": ["Grace Hopper"],
                        "year": 2018,
                        "title": "A saved abstract title",
                        "abstract": "The abstract says the corridor is narrow.",
                    }
                ]
            }
        },
        set(),
    )
    abstract = abstract_rows[0]
    assert abstract["author"] == "Grace Hopper"
    assert abstract["year"] == "2018"
    assert abstract["title"] == "A saved abstract title"
    assert abstract["doi"] == "10.1000/kept-abs"
    saved_text = (uploads_dir(seq) / Path(str(abstract["locator"])).name).read_text(
        encoding="utf-8"
    )
    assert "Grace Hopper" in saved_text
    assert workspace is not None


def test_public_wording_and_shared_rules():
    """AC-cite-keep-8: Public wording. Cursor and Grok Build share the student-facing rules. Build covered."""
    for stage in ("5", "6", "9"):
        cursor = cursor_stage_launch(stage)
        build = stage_launch(stage)
        assert cursor["settings"]["rules"] == build["settings"]["rules"]
        assert cursor["settings"] is build["settings"] or (
            cursor["settings"]["model"] == build["settings"]["model"]
            and cursor["settings"]["fast"] is False
            and build["settings"]["fast"] is False
        )
    rules = stage_launch("5")["settings"]["rules"]
    _assert_plain(rules, allow={"p-3", "p-10"})
    source = Path(__file__).read_text(encoding="utf-8")
    assert ("@pytest.mark." + "parametrize") not in source
    seated = {
        "test_gathered_citations_remain_in_the_stored_draft": "AC-cite-keep-1",
        "test_multi_author_and_lists_remain_after_the_save": "AC-cite-keep-2",
        "test_reviewer_pass_writes_the_first_draft_word_with_citations": "AC-cite-keep-3",
        "test_stage9_does_not_refuse_a_file_that_kept_its_citations": "AC-cite-keep-4",
        "test_ungathered_hyphen_and_missing_references_still_hold": "AC-cite-keep-5",
        "test_an_unreadable_draft_still_does_not_write_a_word_file": "AC-cite-keep-6",
        "test_student_files_stay_plain_and_lookup_fields_stay": "AC-cite-keep-7",
        "test_public_wording_and_shared_rules": "AC-cite-keep-8",
    }
    for name, ident in seated.items():
        doc = inspect.getdoc(globals()[name]) or ""
        assert doc.startswith(ident), doc
        assert f'id="{ident}"' not in source
    gate = inspect.getsource(stage_launch)
    assert "Cursor reads that same row" in gate
    version = REPO.joinpath("pyproject.toml").read_text(encoding="utf-8")
    assert f'version = "{__version__}"' in version
