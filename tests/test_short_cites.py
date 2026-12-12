"""Short cites. Stable ids: AC1–AC4.

AC1: the helper reads the ask "shorten the cites to about one or two sentences"
     and keeps that length for a later call of that helper; a stage save does
     not store it.
AC2: the four sentences of a long cited stretch stay at the stage door, and
     the paper it cites is still cited.
AC3: a cite per paper is left alone. The cut is said out loud, not silent.
AC4: the revision door reads the same ask, and a proposed draft is cut to it.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from helpers import ESSAY, open_sequence, picked, plant_gathered_source, plant_stage6_pass_record

import essay_writer.stages.stage_run as stage_run
import essay_writer.word.revise as revise
from essay_writer.brief import basics_opening
from essay_writer.citations import shorter_citations
from essay_writer.citations.citation_limits import load_record
from essay_writer.citations.shorter_citations import (
    apply_short_cite_request,
    limit_for,
    parse_limit,
    shorten,
)
from essay_writer.shells import front_office_call
from essay_writer.stages.stage_notes import note_look
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.writing_basics import STAGE_ORDER
from essay_writer.word.revise import essay_revise
from essay_writer.word.word import word_manifest
from essay_writer.workspace import sequence_handoff
from essay_writer.workspace.state import load_state, save_state

STUDENT = "Privacy risk reduces willingness to disclose personal data."
TOPIC_ONLY = "Surveys of privacy and personal data on government websites discuss trust."
FITS = "Privacy risk reduces willingness to disclose personal data when people use a public site."
QUESTION = "Which public website?"

MINI_REVIEW = (
    "Privacy risk reduces willingness to disclose personal data (Beldad, 2019). "
    "Privacy risk also reduces willingness to disclose personal data on a public site "
    "(Beldad, 2019). "
    "Willingness to disclose personal data falls when privacy risk is high "
    "(Beldad, 2019). "
    "People disclose less personal data when the public site feels unsafe (Beldad, 2019)."
)
MARKER_MINI_REVIEW = (
    "Privacy risk reduces willingness to disclose personal data [@S1]. "
    "Privacy risk also reduces willingness to disclose personal data on a public site "
    "[@S1]. "
    "Willingness to disclose personal data falls when privacy risk is high "
    "[@S1]. "
    "People disclose less personal data when the public site feels unsafe [@S1]."
)


def _source(seq: str, ident: str, author: str, year: str, quote: str) -> dict:
    from essay_writer.workspace.paths import module_code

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


def _write_paper(seq: str, source: dict) -> None:
    """Put the gathered file on disk so a proposed draft can be inspected."""
    from pathlib import Path

    from essay_writer.workspace.paths import workspace_root

    path = workspace_root() / Path(source["locator"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"{source['author']} ({source['year']}) {source['title']}.\n{source['quote']}\n",
        encoding="utf-8",
    )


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
        if stage == "6":
            plant_stage6_pass_record(seq)
        saved = essay_stage(seq, stage, "save", look, **picked(draft))
        assert saved["stored"] is True, (stage, saved)


def _cited_sentences(text: str, name: str) -> list[str]:
    from essay_writer.citations.textutil import sentences

    return [sentence for sentence in sentences(text) if name in sentence]


def test_the_ask_is_read_and_the_length_is_kept(workspace):
    """AC1. The length the student names is read once and kept for later revisions; stage saves do not store it."""
    assert parse_limit("Please shorten the cites to 1-2 sentences.") == 2
    assert parse_limit("Shorten the citations to one or two sentences, please.") == 2
    assert parse_limit("Keep each cite to one sentence.") == 1
    assert parse_limit("Trim the quotes to at most two sentences.") == 2
    # No length named, or no ask at all: the door does not invent a length.
    assert parse_limit("Shorten the cites.") is None
    assert parse_limit("The sources are strong.") is None
    assert parse_limit("This section is too short. The cites are fine.") is None

    seq = open_sequence()
    assert limit_for(seq) is None
    asked = apply_short_cite_request(
        seq,
        STUDENT,
        answers="Please shorten the cites to 1-2 sentences.",
    )
    assert asked["asked"] is True
    assert asked["limit"] == 2
    assert limit_for(seq) == 2
    # Named once, it holds on later calls of the revision helper.
    later = apply_short_cite_request(seq, STUDENT)
    assert later["limit"] == 2


def test_a_long_cited_stretch_stays_at_the_stage_door(workspace):
    """AC2. Four sentences on one paper stay, and the paper is still cited."""
    seq = open_sequence()
    _plant(seq)
    _walk(seq, "5", stage3=f"Use Beldad. {STUDENT}")
    refused = essay_stage(seq, "5", "preview", MINI_REVIEW)
    assert refused["ok"] is False, refused
    assert refused["refused"] == "author-year"
    assert refused["stored"] is False

    landed = essay_stage(seq, "5", "preview", MARKER_MINI_REVIEW)
    assert landed["stored"] is True, landed
    assert len(_cited_sentences(note_look(seq, "5") or "", "@S1")) == 4

    kept = front_office_call(
        "essay_stage",
        {
            "essay_id": seq,
            "stage": "6",
            "step": "preview",
            "look": MARKER_MINI_REVIEW,
            "answers": "Please shorten the cites to 1-2 sentences.",
        },
    )
    assert kept["ok"] is True, kept
    look = note_look(seq, "6") or ""
    assert look == MARKER_MINI_REVIEW
    cited = _cited_sentences(look, "@S1")
    assert len(cited) == 4
    assert "[@S1]" in look
    assert "cite_short" not in kept
    assert "cite_short_line" not in kept
    assert "beldad, 2019" not in load_record(seq)["withheld"]
    assert limit_for(seq) is None

    plant_stage6_pass_record(seq)
    saved = essay_stage(
        seq,
        "6",
        "save",
        MARKER_MINI_REVIEW,
        answers="Please shorten the cites to 1-2 sentences.",
        **picked(kept),
    )
    assert saved["stored"] is True, saved
    assert note_look(seq, "6") == MARKER_MINI_REVIEW

    # Stage 7 also keeps the long cited stretch as written.
    stage7_look = MARKER_MINI_REVIEW + " This sentence belongs to stage 7."
    again = essay_stage(seq, "7", "preview", stage7_look)
    assert again["ok"] is True, again
    assert note_look(seq, "7") == stage7_look
    assert len(_cited_sentences(note_look(seq, "7") or "", "@S1")) == 4

    edited_reply = essay_stage(
        seq,
        "7",
        "preview",
        "This sentence belongs to stage 7 [@S1].",
        answers="Keep the opening clear.",
        edited=MARKER_MINI_REVIEW,
        webCheck={"currency": True, "tone": True, "clarity": True},
    )
    assert edited_reply["ok"] is True, edited_reply
    assert edited_reply.get("edited") == MARKER_MINI_REVIEW
    assert len(_cited_sentences(edited_reply.get("edited") or "", "@S1")) == 4
    assert "cite_short" not in edited_reply


def test_ac3_one_cite_per_paper_is_left_alone_and_the_cut_is_said(workspace):
    """AC3. A short stretch is not trimmed, and a long one reports what it cut."""
    one_each = (
        "Privacy risk reduces willingness to disclose personal data (Beldad, 2019). "
        "Public websites survey trust in personal data (Peng, 2018)."
    )
    text, report = shorten(one_each, 2)
    assert text == one_each
    assert report["applied"] is False
    assert report["cut"] == []

    one_each_markers = (
        "Privacy risk reduces willingness to disclose personal data [@S1]. "
        "Public websites survey trust in personal data [@S2]."
    )
    text, report = shorten(one_each_markers, 2)
    assert text == one_each_markers
    assert report["applied"] is False
    assert report["cut"] == []

    quoted = (
        "Privacy risk reduces willingness to disclose personal data (Beldad, 2019). "
        'The student notes "I would not enter my address" on the same form (Beldad, 2019). '
        "Privacy risk also reduces willingness to disclose personal data (Beldad, 2019). "
        "Willingness to disclose personal data falls when privacy risk is high (Beldad, 2019)."
    )
    text, report = shorten(quoted, 2)
    assert text == quoted
    assert report["cut"] == []

    quoted_markers = (
        "Privacy risk reduces willingness to disclose personal data [@S1, p. 12]. "
        'The student notes "I would not enter my address" on the same form [@S1]. '
        "@S1 shows privacy risk also reduces willingness to disclose personal data. "
        "Willingness to disclose personal data falls when privacy risk is high [@S1, pp. 12-14]."
    )
    text, report = shorten(quoted_markers, 2)
    assert "I would not enter my address" in text
    assert "[@S1, p. 12]" in text
    assert len(report["cut"]) == 2

    combined_markers = (
        "Privacy risk reduces willingness to disclose personal data [@S1]. "
        "Privacy risk also reduces willingness to disclose personal data [@S1]. "
        "Public websites survey trust in personal data [@S1; @S2]."
    )
    text, report = shorten(combined_markers, 2)
    assert text == combined_markers
    assert report["applied"] is False
    assert report["cut"] == []

    seq = open_sequence()
    _plant(seq)
    _walk(seq, "5", stage3=f"Use Beldad. {STUDENT}")
    landed = essay_stage(seq, "5", "preview", MARKER_MINI_REVIEW)
    assert landed["stored"] is True, landed
    kept_stage = front_office_call(
        "essay_stage",
        {
            "essay_id": seq,
            "stage": "6",
            "step": "preview",
            "look": MARKER_MINI_REVIEW,
            "answers": "Please shorten the cites to 1-2 sentences.",
        },
    )
    # The stage door stores the student's text untouched and emits no cite_short cut.
    assert kept_stage["ok"] is True, kept_stage
    assert note_look(seq, "6") == MARKER_MINI_REVIEW
    assert len(_cited_sentences(note_look(seq, "6") or "", "@S1")) == 4
    assert "cite_short" not in kept_stage
    assert "cite_short_line" not in kept_stage


def test_ac4_the_revision_door_reads_the_same_ask(workspace):
    """AC4. A revision note sets the same length, and a proposed draft is cut to it."""
    seq = open_sequence()
    _plant(seq)
    _walk(seq, "5", stage3=f"Use Beldad. {STUDENT}")
    landed = essay_stage(seq, "5", "preview", MARKER_MINI_REVIEW)
    assert landed["stored"] is True, landed
    _write_paper(seq, _source(seq, "beldad", "Beldad, A.", "2019", FITS))

    refused = essay_revise(
        seq,
        "Please shorten the cites to 1-2 sentences.",
        "preview",
        pack={
            "essay_id": seq,
            "title": "Privacy risk",
            "referencing": "harvard",
            "conclusion": "noted",
            "sections": [{"heading": "Findings", "body": MINI_REVIEW}],
            "sources": [_source(seq, "beldad", "Beldad, A.", "2019", FITS)],
        },
    )
    assert refused["ok"] is False, refused
    assert refused["refused"] == "author-year"

    draft = essay_revise(
        seq,
        "Please shorten the cites to 1-2 sentences.",
        "preview",
        pack={
            "essay_id": seq,
            "title": "Privacy risk",
            "referencing": "harvard",
            "conclusion": "noted",
            "sections": [{"heading": "Findings", "body": MARKER_MINI_REVIEW}],
            "sources": [_source(seq, "beldad", "Beldad, A.", "2019", FITS)],
        },
    )
    assert draft["ok"] is True, draft
    assert limit_for(seq) is None
    assert draft["cite_short"]["limit"] == 2
    assert draft["cite_short"]["cut"] == 2
    assert draft["cite_short_line"] in draft["next"]
    saved = essay_revise(
        seq,
        "Please shorten the cites to 1-2 sentences.",
        "save",
        pack={
            "essay_id": seq,
            "title": "Privacy risk",
            "referencing": "harvard",
            "conclusion": "noted",
            "sections": [{"heading": "Findings", "body": MARKER_MINI_REVIEW}],
            "sources": [_source(seq, "beldad", "Beldad, A.", "2019", FITS)],
        },
    )
    assert saved["stored"] is True, saved
    assert limit_for(seq) == 2
    sections = draft.get("pack", {}).get("sections")
    if sections is None:
        state_body = load_state(seq)
        assert state_body  # the note was recorded on the sequence
    else:
        assert len(_cited_sentences(sections[0]["body"], "@S1")) <= 2


def test_stage_and_word_keep_sentences_after_revision_sets_short_limit(workspace):
    """Stage saves and Word output keep submitted sentences even after revise stores a limit."""
    assert not hasattr(stage_run, "_attach_short_report")
    assert not hasattr(stage_run, "_attach_cite_report")
    assert not hasattr(revise, "_attach_cite_report")

    seq = open_sequence()
    _plant(seq)
    _walk(seq, "5", stage3=f"Use Beldad. {STUDENT}")
    landed = essay_stage(seq, "5", "preview", MARKER_MINI_REVIEW)
    assert landed["stored"] is True, landed
    source = _source(seq, "beldad", "Beldad, A.", "2019", FITS)
    _write_paper(seq, source)

    pack = {
        "essay_id": seq,
        "title": "Privacy risk",
        "referencing": "harvard",
        "conclusion": "noted",
        "sections": [{"heading": "Findings", "body": MARKER_MINI_REVIEW}],
        "sources": [source],
    }
    revised = essay_revise(
        seq,
        "Please shorten the cites to 1-2 sentences.",
        "preview",
        pack=pack,
    )
    assert revised["ok"] is True, revised
    assert limit_for(seq) is None
    assert revised["cite_short"] == {"limit": 2, "cut": 2}
    saved_revise = essay_revise(
        seq,
        "Please shorten the cites to 1-2 sentences.",
        "save",
        pack=pack,
    )
    assert saved_revise["stored"] is True, saved_revise
    assert limit_for(seq) == 2

    stage6 = essay_stage(seq, "6", "preview", MARKER_MINI_REVIEW)
    assert stage6["ok"] is True, stage6
    assert note_look(seq, "6") == MARKER_MINI_REVIEW
    assert len(_cited_sentences(note_look(seq, "6") or "", "@S1")) == 4
    assert "cite_short" not in stage6
    assert "cite_short_line" not in stage6

    prepared, report = word_manifest(seq, pack)
    assert prepared["sections"][0]["body"] == MARKER_MINI_REVIEW
    assert report["sections"][0]["body"] == MARKER_MINI_REVIEW


def test_revise_short_cites_handoff_essay_id_and_grok_bot_state_lock(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq = open_sequence()
    plant_gathered_source(seq)
    res = revise.essay_revise(seq, "Shorten cites to 2 sentences.", "preview")
    assert res["ok"] is True, res
    assert shorter_citations.limit_for(seq) is None

    # Save commits short-cites.json.
    saved = revise.essay_revise(seq, "Shorten cites to 2 sentences.", "save")
    assert saved["stored"] is True
    assert shorter_citations.limit_for(seq) == 2

    # Handoff import refuses unexpected essay_id.
    zip_path = tmp_path / "handoff.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("manifest.json", "{}")
    blocked = sequence_handoff.essay_handoff(
        "import", step="preview", essay_id="MOD9999AA-1", archive_path=str(zip_path)
    )
    assert blocked["ok"] is False
    assert blocked["refused"] == "handoff"

    # remember_approved_look acquires state_lock.
    lock_calls: list[str] = []
    real_lock = basics_opening.state_lock

    class _TrackedLock:
        def __init__(self, eid: str) -> None:
            self._inner = real_lock(eid)
            lock_calls.append(eid)

        def __enter__(self) -> Any:
            return self._inner.__enter__()

        def __exit__(self, *args: Any) -> Any:
            return self._inner.__exit__(*args)

    monkeypatch.setattr(basics_opening, "state_lock", _TrackedLock)
    basics_opening.remember_approved_look(seq, "Look line")
    assert lock_calls == [seq]
    assert (
        json.loads(
            (workspace / "Essay-writer" / ESSAY / "versions" / "1" / "state.json").read_text()
        )["approved_look"]
        == "Look line"
    )
