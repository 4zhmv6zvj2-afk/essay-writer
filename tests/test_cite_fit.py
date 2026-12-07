"""Body-cite gate. Stable ids: AC1–AC5.

AC1: a gathered citation stays on the record. A citation that names no
gathered source is held for a student ask without editing the draft text.
AC2: a gathered citation stays without waiting for a yes.
AC3: after the student rejects a cite, that cite stays out. A gathered
replacement stays.
AC4: the gate is the writer path for stages 5, 6, 7, and 8, not a stage-6 branch.
AC5: Cursor and Grok Build share the stage row and this gate.
"""

from __future__ import annotations

from pathlib import Path

from helpers import open_sequence, picked

from essay_writer.citation_limits import apply_body_cites, load_record
from essay_writer.paths import module_code
from essay_writer.revise import essay_revise
from essay_writer.server import HANDLERS
from essay_writer.shells import cursor_shell, front_office, front_office_call
from essay_writer.specialists.writer import BODY_CITE_STAGES, land_body_cites
from essay_writer.stage_command import stage_launch
from essay_writer.stage_notes import _note_look
from essay_writer.stage_run import essay_stage
from essay_writer.stage_start import stage_host_launch
from essay_writer.state import load_state, save_state
from essay_writer.textutil import prepare_word_citations, reference_line
from essay_writer.word import word_manifest
from essay_writer.writing_basics import STAGE_ORDER

REPO = Path(__file__).resolve().parents[1]
STUDENT = "Privacy risk reduces willingness to disclose personal data."
TOPIC_ONLY = "Surveys of privacy and personal data on government websites discuss trust."
FITS = "Privacy risk reduces willingness to disclose personal data when people use a public site."


def _source(seq: str, ident: str, author: str, year: str, quote: str, short_id: str = "") -> dict:
    module = module_code(seq)
    row = {
        "id": ident,
        "author": author,
        "year": year,
        "title": author.split(",")[0],
        "locator": f"uploads/{module}/{ident}.md",
        "quote": quote,
        "origin": "upload",
    }
    if short_id:
        row["short_id"] = short_id
    return row


def _plant(seq: str) -> None:
    state = load_state(seq)
    state["research"] = {
        "summary": {
            "sources": [
                _source(seq, "peng", "Peng, W.", "2018", TOPIC_ONLY, short_id="S1"),
                _source(seq, "oconnor", "O'Connor, C.", "2021", FITS, short_id="S2"),
                _source(seq, "beldad", "Beldad, A.", "2019", FITS, short_id="S3"),
                _source(seq, "yamoah", "Yamoah, F.", "2020", TOPIC_ONLY, short_id="S4"),
            ]
        },
        "full": None,
    }
    save_state(seq, state)


def _walk(seq: str, stop: str, *, stage3: str, start: str | None = None) -> None:
    begun = start is None
    for stage in STAGE_ORDER:
        if not begun:
            if stage == start:
                begun = True
            else:
                continue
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


def _write_paper(source: dict) -> None:
    from essay_writer.paths import workspace_root

    locator = Path(source["locator"])
    path = workspace_root() / locator
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"{source['author']} ({source['year']}) {source['title']}.\n{source['quote']}\n",
        encoding="utf-8",
    )


def _refs(sources: list) -> str:
    return "\n".join(reference_line(source) for source in sources if isinstance(source, dict))


def test_a_gathered_cite_stays_and_an_ungathered_cite_stays_out(workspace):
    """AC1. Peng is gathered, so it is kept. Nobody is not gathered, so it is held without editing text."""
    seq = open_sequence()
    _plant(seq)
    _walk(seq, "5", stage3=STUDENT)
    look_in = (
        "Privacy risk reduces willingness to disclose personal data (Peng, 2018; Nobody, 1999)."
    )
    refused = front_office_call(
        "essay.stage",
        {"essay_id": seq, "stage": "5", "step": "preview", "look": look_in},
    )
    assert refused["ok"] is False, refused
    assert refused["refused"] == "author-year"
    prose_fitted = apply_body_cites(seq, "5", look_in)
    assert prose_fitted["applied"] is False
    assert prose_fitted["held"] == []
    marker_in = "Privacy risk reduces willingness to disclose personal data [@S1; @S99]."
    fitted = apply_body_cites(seq, "5", marker_in)
    assert fitted["text"] == marker_in
    held = {item["token"]: item["reason"] for item in fitted["held"]}
    assert held["s99"] == "claim-fit"
    assert "s1" not in held
    assert load_record(seq)["withheld"] == ["s99"]
    unknown = front_office_call(
        "essay.stage",
        {
            "essay_id": seq,
            "stage": "5",
            "step": "preview",
            "look": "Privacy risk reduces willingness to disclose personal data [@S1; @S99].",
        },
    )
    assert unknown["ok"] is False, unknown
    assert unknown["refused"] == "source-marker"
    draft = front_office_call(
        "essay.stage",
        {
            "essay_id": seq,
            "stage": "5",
            "step": "preview",
            "look": "Privacy risk reduces willingness to disclose personal data [@S1].",
        },
    )
    assert draft["ok"] is True, draft
    assert draft["stored"] is True
    assert "[@S1]" in (_note_look(seq, "5") or "")

    peng = _source(seq, "peng", "Peng, W.", "2018", TOPIC_ONLY)
    _write_paper(peng)
    from essay_writer.not_in_sources import gather_sources

    gathered, issues = gather_sources(seq, [peng])
    assert issues == []
    assert gathered[0]["author"] == "Peng, W."
    sources, sections = prepare_word_citations(
        seq,
        [peng],
        [{"heading": "Findings", "body": look_in}],
    )
    assert "Peng" in _refs(sources)
    assert "Nobody" in sections[0]["body"]
    _pack, report = word_manifest(
        seq,
        {
            "essay_id": seq,
            "title": "Privacy risk",
            "referencing": "harvard",
            "conclusion": "open",
            "sections": [{"heading": "Findings", "body": look_in}],
            "sources": [peng],
        },
    )
    rendered = " ".join(section["body"] for section in report["sections"])
    assert "Peng" in rendered
    assert "Nobody" in rendered


def test_a_gathered_cite_stays_without_waiting_for_a_yes(workspace):
    """AC2. O'Connor is gathered. The save keeps it without waiting for a yes."""
    seq = open_sequence()
    _plant(seq)
    _walk(seq, "5", stage3=STUDENT)
    refused = front_office_call(
        "essay.stage",
        {
            "essay_id": seq,
            "stage": "5",
            "step": "preview",
            "look": _cited("O'Connor", "2021"),
        },
    )
    assert refused["ok"] is False, refused
    assert refused["refused"] == "author-year"
    asked = front_office_call(
        "essay.stage",
        {
            "essay_id": seq,
            "stage": "5",
            "step": "preview",
            "look": f"{STUDENT.rstrip('.')} [@S2].",
        },
    )
    assert asked["stored"] is True, asked
    assert "[@S2]" in (_note_look(seq, "5") or "")
    assert "cite_ask" not in asked
    assert "o'connor, 2021" not in load_record(seq)["withheld"]

    again = front_office_call(
        "essay.stage",
        {
            "essay_id": seq,
            "stage": "6",
            "step": "preview",
            "look": f"{STUDENT.rstrip('.')} [@S2].",
        },
    )
    assert again["ok"] is True, again
    landed = _note_look(seq, "6") or ""
    assert "[@S2]" in landed
    assert "cite_ask" not in again
    assert "o'connor, 2021" not in load_record(seq)["withheld"]
    sources, sections = prepare_word_citations(
        seq,
        [_source(seq, "oconnor", "O'Connor, C.", "2021", FITS)],
        [{"heading": "Findings", "body": _cited("O'Connor", "2021")}],
    )
    assert "O'Connor" in _refs(sources)
    assert "O'Connor" in sections[0]["body"]


def test_ac3_failed_swap_does_not_restore_rejected_cite(workspace):
    """AC3. Beldad was rejected. Yamoah does not fit. Beldad is not put back."""
    seq = open_sequence()
    _plant(seq)
    _walk(seq, "5", stage3=f"Use Beldad. {STUDENT}")
    landed = apply_body_cites(seq, "5", _cited("Beldad", "2019"))
    assert "(Beldad, 2019)" in landed["text"]
    assert landed["held"] == []

    swapped = apply_body_cites(
        seq,
        "6",
        "Privacy risk reduces willingness to disclose personal data [@S3; @S4].",
        answers="swap Beldad for Yamoah",
    )
    look = swapped["text"]
    assert look == "Privacy risk reduces willingness to disclose personal data [@S3; @S4]."
    held = {item["token"]: item["reason"] for item in swapped["held"]}
    assert held["s3"] == "rejected"
    assert "s4" not in held
    withheld = set(load_record(seq)["withheld"])
    assert "s3" in withheld
    assert "s4" not in withheld
    sources, sections = prepare_word_citations(
        seq,
        [
            _source(seq, "beldad", "Beldad, A.", "2019", FITS, short_id="S3"),
            _source(seq, "yamoah", "Yamoah, F.", "2020", TOPIC_ONLY, short_id="S4"),
        ],
        [
            {
                "heading": "Findings",
                "body": "Privacy risk reduces willingness to disclose personal data [@S3; @S4].",
            }
        ],
    )
    refs = _refs(sources)
    assert "Beldad" not in refs
    assert "@S4" in sections[0]["body"] and "Yamoah" in refs


def test_ac4_gate_is_shared_writer_path_not_stage6_only(workspace):
    """AC4. Stages 5, 6, 7, and 8 use one writer function. Stage 6 is not a private branch."""
    assert BODY_CITE_STAGES == frozenset({"5", "6", "7", "8"})
    assert "annotated-bibliography" not in BODY_CITE_STAGES
    assert "critical-review" not in BODY_CITE_STAGES
    assert "9" not in BODY_CITE_STAGES
    assert cursor_shell()["handlers"]["essay.stage"] is HANDLERS["essay.stage"]
    assert front_office()["handlers"]["essay.stage"] is HANDLERS["essay.stage"]

    seq = open_sequence()
    _plant(seq)
    _walk(seq, "5", stage3=STUDENT)
    gathered = f"{STUDENT.rstrip('.')} [@S1]."
    missing = f"{STUDENT.rstrip('.')} [@S99]."
    reasons = []
    for stage in ("5", "6", "7", "8"):
        kept = apply_body_cites(seq, stage, gathered)
        assert "[@S1]" in kept["text"]
        assert kept["held"] == []
        result = apply_body_cites(seq, stage, missing)
        assert result["text"] == missing
        assert result["applied"] is True
        reasons.append(result["held"][0]["reason"])
    assert reasons == ["claim-fit", "claim-fit", "claim-fit", "claim-fit"]

    untouched = _cited("Peng", "2018")
    for stage in ("annotated-bibliography", "critical-review", "9"):
        skipped = land_body_cites(seq, stage, untouched)
        assert skipped["applied"] is False
        assert skipped["text"] == untouched

    _walk(seq, "8", stage3=STUDENT, start="5")
    refused8 = essay_stage(
        seq,
        "8",
        "preview",
        "Privacy risk reduces willingness to disclose personal data (Peng, 2018; Nobody, 1999).",
    )
    assert refused8["ok"] is False, refused8
    assert refused8["refused"] == "author-year"
    stage8 = essay_stage(
        seq,
        "8",
        "preview",
        "Privacy risk reduces willingness to disclose personal data [@S1].",
    )
    assert stage8["ok"] is True, stage8
    note = _note_look(seq, "8") or ""
    assert "[@S1]" in note
    assert "Nobody" not in note
    rev_refused = essay_revise(
        seq,
        "Privacy risk reduces willingness to disclose personal data (Peng, 2018).",
        "preview",
    )
    assert rev_refused["ok"] is False
    assert rev_refused["refused"] == "author-year"


def test_excerpt_supports_a_sentence_that_does_not_repeat_it():
    """A locked excerpt can support a sentence that adds its own words."""
    from essay_writer.citation_limits import same_idea

    paraphrase = (
        "Privacy risk reduces willingness to disclose personal data "
        "on a public website that feels unsafe."
    )
    assert same_idea(paraphrase, FITS) is True
    assert same_idea(STUDENT, TOPIC_ONLY) is False


def test_ac5_build_covered_cursor_and_grok_build(workspace):
    """AC5. The stage row is shared, and fast stays off."""
    for stage in ("5", "6", "7", "8"):
        cursor = stage_host_launch(stage)
        build = stage_launch(stage)
        assert cursor["settings"] is build["settings"] or (
            cursor["settings"]["model"] == build["settings"]["model"]
            and cursor["settings"]["fast"] == build["settings"]["fast"]
            and cursor["settings"]["reasoning"] == build["settings"]["reasoning"]
        )
        assert cursor["settings"]["model"] == "grok-4.7"
        assert build["settings"]["model"] == "grok-4.7"
        assert cursor["settings"]["fast"] is False
        assert build["settings"]["fast"] is False
        model = cursor["command"][cursor["command"].index("--model") + 1]
        assert model == "grok-4.7"
        assert "fast" not in model.casefold()
        assert cursor["command"] == build["command"]
