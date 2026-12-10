"""Submit-file review pass. A false or stale pass does not unlock that Word file.

AC1. A pass with no submit hash, or a pass whose file changed, does not unlock
the final Word file or the final step.
AC2. A pass unlocks only after citations are on that submit file.
AC3. Stage 6 answers the assignment question only. It does not check format,
rewrite the draft, or fill gaps.
AC4. The writer seat cannot clear the review.
AC5. Front office stage 9 stops without marking again.
: Grok Bot and Grok Build call submit_pass_unlocked.
"""

import inspect
import json

from docx import Document
from helpers import ESSAY, TOPIC, card_digest_for, open_sequence, pack, source, write_upload

from essay_writer.late_chain import finish_stage_reply
from essay_writer.paths import work_dir
from essay_writer.research import essay_research_summary
from essay_writer.review import (
    PERSON_BLOCK,
    eqr_verdict,
    essay_review,
    writer_clears_left,
)
from essay_writer.specialists.grok_bot import front_office_stage9
from essay_writer.specialists.reviewer import (
    HIGHEST_BAND,
    REVIEW_PROMPT,
    answers_assignment_question,
    stage6_scope,
    submit_pass_unlocked,
)
from essay_writer.stage_command import eqr_pass_unlock as build_unlock
from essay_writer.stage_command import stage_launch
from essay_writer.stage_list import final_review
from essay_writer.stage_start import eqr_pass_unlock as cursor_unlock
from essay_writer.stage_start import stage_host_launch
from essay_writer.state import load_state, save_state
from essay_writer.validate import essay_pack_validate
from essay_writer.word import essay_pack_render_word

CONSTITUTION = "This is a report. How do chokepoints constrain the corridor?"
QUESTION = "Chokepoints constrain the corridor."


def _pack() -> dict:
    body = pack()
    body["sources"] = [dict(body["sources"][0], short_id="S1")]
    body["sections"] = [
        {
            "heading": section["heading"],
            "body": section["body"].replace("(Smith, 2020)", "[@S1]"),
        }
        for section in body["sections"]
    ]
    return body


def _ready(workspace) -> str:
    write_upload(workspace)
    brief = workspace / "Essay-writer" / ESSAY / "brief.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    brief.write_text(
        "Genre: report\nQuestion: How do chokepoints constrain the corridor?\n",
        encoding="utf-8",
    )
    seq = open_sequence()
    row = dict(source(), short_id="S1")
    essay_research_summary(seq, TOPIC, "preview", [row])
    essay_research_summary(
        seq, TOPIC, "save", [row], previewFingerprint=card_digest_for(seq, "essay_research_summary")
    )
    essay_pack_validate(seq, _pack(), "preview")
    essay_pack_validate(seq, _pack(), "save")
    return seq


def _docx(path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    for line in lines:
        document.add_paragraph(line)
    document.save(str(path))


def _submit(seq: str):
    return work_dir(seq) / "output" / f"{seq}.docx"


def _review(seq: str, stage: str, verdict: str = "PASS") -> dict:
    drafted = essay_review(seq, stage, verdict, "preview", constitution=CONSTITUTION)
    assert drafted["ok"] is True, drafted
    stored = essay_review(seq, stage, verdict, "save", constitution=CONSTITUTION)
    assert stored["stored"] is True, stored
    return stored


def _word(seq: str, phase: str) -> dict:
    return essay_pack_render_word(seq, _pack(), phase, stage="9")


def test_false_and_stale_pass_cannot_unlock_the_submit_file(workspace):
    """AC1 and AC2. No citations refuses the pass. A changed file, then a pass with no hash, stays locked."""
    seq = _ready(workspace)
    path = _submit(seq)
    _docx(path, ["This is a report. How do chokepoints constrain the corridor?"])
    refused_review = essay_review(seq, "9", "PASS", "preview", constitution=CONSTITUTION)
    assert refused_review["ok"] is False
    assert (
        refused_review["reason"] == "The opened Word file has no citations. Nothing was recorded."
    )
    assert refused_review.get("stored") is not True
    bare = submit_pass_unlocked(seq)
    assert bare["unlocked"] is False
    assert bare["reason"] == "missing"
    assert eqr_verdict(seq, "9") is None
    preview = _word(seq, "preview")
    assert preview["ok"] is False
    assert preview["wrote"] is False
    assert preview["refused"] == "stage"
    blocked = _word(seq, "save")
    assert blocked["ok"] is False
    assert blocked["wrote"] is False
    assert blocked["refused"] == "stage"
    assert not blocked.get("stored")
    text, verdict = final_review(seq)
    assert text == "The Word file has no citations. That block is shown before the final Word."
    assert verdict == "citations"

    _docx(
        path,
        ["This is a report. How do chokepoints constrain the corridor? [@S1]."],
    )
    _review(seq, "9")
    fresh = submit_pass_unlocked(seq)
    assert fresh["unlocked"] is True
    assert fresh["reason"] == "pass"
    assert eqr_verdict(seq, "9") == "PASS"
    assert final_review(seq) == (None, "PASS")
    refused9 = _word(seq, "save")
    assert refused9["ok"] is False
    assert refused9["wrote"] is False
    assert refused9["refused"] == "stage"
    from essay_writer.stage7 import load_stage7, save_stage7

    stage7 = load_stage7(seq)
    stage7["edited"] = True
    save_stage7(seq, stage7)
    assert essay_pack_render_word(seq, _pack(), "preview", stage="7")["wrote"] is False
    written = essay_pack_render_word(seq, _pack(), "save", stage="7")
    assert written["wrote"] is True, written
    after_write = submit_pass_unlocked(seq)
    assert after_write["unlocked"] is False
    assert after_write["reason"] == "stale"
    assert final_review(seq)[1] != "PASS"
    assert _word(seq, "save")["refused"] == "stage"

    state = load_state(seq)
    state["eqr"]["9"]["submit_sha256"] = ""
    state["eqr"]["9"]["word_opened"] = False
    save_state(seq, state)
    false_pass = submit_pass_unlocked(seq)
    assert false_pass["unlocked"] is False
    assert false_pass["reason"] == "false"
    assert eqr_verdict(seq, "9") is None
    assert _word(seq, "save")["refused"] == "stage"
    assert final_review(seq)[1] != "PASS"


def test_stage6_answers_the_question_only(workspace):
    """AC3. Format is not the stage 6 check. The draft file is not rewritten."""
    seq = _ready(workspace)
    assert stage6_scope() == {
        "judges": "answers-the-question",
        "format": False,
        "freeflow": False,
        "gap_fill": False,
    }
    assert "format" not in inspect.getsource(answers_assignment_question).casefold()
    assert answers_assignment_question(seq, "Format: report. The margins are wide.") is False
    assert answers_assignment_question(seq, QUESTION) is True
    sentence = "Stage 6 answers only whether the draft answers the assignment question."
    assert sentence in REVIEW_PROMPT
    assert "It does not check format." in REVIEW_PROMPT
    assert "It does not rewrite the draft." in REVIEW_PROMPT
    assert "It does not fill gaps." in REVIEW_PROMPT
    assert "Format and citations stay with the writer." in REVIEW_PROMPT
    assert "invent-forbid" not in (REVIEW_PROMPT).casefold()
    for row in ("argument", "evidence", "critical thinking"):
        assert row not in HIGHEST_BAND.casefold()

    path = _submit(seq)
    _docx(path, ["Format: report. The margins are wide."])
    before = path.read_bytes()
    refused = essay_review(seq, "6", "PASS", "preview", constitution=CONSTITUTION)
    assert refused["ok"] is False
    assert refused["stored"] is not True
    assert "answers the assignment question" in refused["reason"]
    assert "format" not in refused["reason"].casefold()
    assert path.read_bytes() == before
    assert "eqr" not in load_state(seq)

    _docx(path, [QUESTION])
    _review(seq, "6")
    assert eqr_verdict(seq, "6") == "PASS"
    assert submit_pass_unlocked(seq)["unlocked"] is False


def test_writer_cannot_self_clear(workspace):
    """AC4. The writer seat does not record a pass, and it does not unlock one."""
    assert writer_clears_left() == 0
    seq = _ready(workspace)
    before = json.dumps(load_state(seq).get("eqr"))
    refused = essay_review(seq, "9", "PASS", "save", seat="writer", constitution=CONSTITUTION)
    assert refused["ok"] is False
    assert refused["refused"] == "seat"
    assert refused["writer_clears_left"] == 0
    assert PERSON_BLOCK in refused["reason"]
    assert json.dumps(load_state(seq).get("eqr")) == before
    assert submit_pass_unlocked(seq)["unlocked"] is False
    assert writer_clears_left() == 0


def test_front_office_stage9_does_not_remark(workspace, monkeypatch):
    """AC5. Stage 9 stops. It does not mark, rewrite, or fill gaps."""
    seq = _ready(workspace)
    path = _submit(seq)
    _docx(path, [f"This is a report. {QUESTION} [@S1]."])
    _review(seq, "9")
    state = load_state(seq)
    state["eqr"]["9"]["submit_sha256"] = "0" * 64
    save_state(seq, state)
    seen = json.dumps(load_state(seq).get("eqr"), sort_keys=True)

    def _boom(*_args, **_kwargs):
        raise AssertionError("stage 9 marked again")

    monkeypatch.setattr("essay_writer.review.essay_review", _boom)
    stop = front_office_stage9(seq)
    assert stop["stopped"] is True
    assert stop["remarked"] is False
    assert stop["freeflow"] is False
    assert stop["gap_fill"] is False
    assert stop["reason"] == "stale"
    body = finish_stage_reply({"ok": True, "stored": True, "next": "Kept."}, seq, "9")
    assert body["fo_stop"] is True
    assert body["remarked"] is False
    assert body["freeflow"] is False
    assert body["gap_fill"] is False
    assert body["submit_pass"] == "stale"
    assert json.dumps(load_state(seq).get("eqr"), sort_keys=True) == seen
    source = inspect.getsource(front_office_stage9)
    assert "essay_review" not in source
    assert "build_findings" not in source
    for office in (cursor_unlock, build_unlock):
        assert office(seq)["reason"] == "stale"
        assert "submit_pass_unlocked" in office.__code__.co_names


def test_cursor_and_grok_build_share_the_unlock(workspace):
    """One unlock function, and the same stage 6 review sentence."""
    seq = _ready(workspace)
    cursor = stage_host_launch("eqr")
    build = stage_launch("eqr")
    assert cursor["settings"]["prompt_overlay"] == build["settings"]["prompt_overlay"]
    assert (
        "Stage 6 answers only whether the draft answers the assignment question."
        in cursor["settings"]["rules"]
    )
    assert cursor["settings"]["rules"] == build["settings"]["rules"]
    assert cursor_unlock(seq) == build_unlock(seq) == submit_pass_unlocked(seq)
    assert "submit_pass_unlocked" in cursor_unlock.__code__.co_names
    assert "submit_pass_unlocked" in build_unlock.__code__.co_names


def test_stage9_pass_binds_draft_and_sources_records(workspace):
    """Changing draft.json or sources.json locks a stage 9 pass without writing files."""
    seq = _ready(workspace)
    path = _submit(seq)
    _docx(path, [f"This is a report. {QUESTION} [@S1]."])
    folder = work_dir(seq)
    draft_path = folder / "draft.json"
    sources_path = folder / "sources.json"
    initial_draft = json.dumps({"title": "Draft", "sections": []}, indent=2)
    initial_sources = json.dumps({"written": True, "entries": [{"short_id": "S1"}]}, indent=2)
    draft_path.write_text(initial_draft, encoding="utf-8")
    sources_path.write_text(initial_sources, encoding="utf-8")

    _review(seq, "9")
    record = load_state(seq)["eqr"]["9"]
    assert isinstance(record.get("record_sha256"), str)
    assert len(record["record_sha256"]) == 64
    assert isinstance(record.get("submit_sha256"), str) and len(record["submit_sha256"]) == 64
    assert submit_pass_unlocked(seq)["unlocked"] is True

    draft_path.write_text(
        json.dumps({"title": "Edited draft", "sections": []}, indent=2),
        encoding="utf-8",
    )
    state_before = (folder / "state.json").read_bytes()
    word_before = path.read_bytes()
    locked_draft = submit_pass_unlocked(seq)
    assert locked_draft["unlocked"] is False
    assert locked_draft["reason"] not in {"pass", "stale"}
    assert (folder / "state.json").read_bytes() == state_before
    assert path.read_bytes() == word_before
    assert eqr_verdict(seq, "9") is None

    draft_path.write_text(initial_draft, encoding="utf-8")
    assert submit_pass_unlocked(seq)["unlocked"] is True

    sources_path.write_text(
        json.dumps({"written": True, "entries": [{"short_id": "S2"}]}, indent=2),
        encoding="utf-8",
    )
    state_before = (folder / "state.json").read_bytes()
    word_before = path.read_bytes()
    locked_sources = submit_pass_unlocked(seq)
    assert locked_sources["unlocked"] is False
    assert locked_sources["reason"] not in {"pass", "stale"}
    assert (folder / "state.json").read_bytes() == state_before
    assert path.read_bytes() == word_before
    assert eqr_verdict(seq, "9") is None

    sources_path.write_text(initial_sources, encoding="utf-8")
    assert submit_pass_unlocked(seq)["unlocked"] is True

    _docx(path, [f"This is a report. {QUESTION} [@S1]. Revised."])
    stale = submit_pass_unlocked(seq)
    assert stale["unlocked"] is False
    assert stale["reason"] == "stale"


def test_stage9_pass_covers_absent_records_and_keeps_word_only_compat(workspace):
    """Absent records at pass time stay bound, while Word-only planted passes remain unlocked."""
    from helpers import plant_stage9_pass

    seq = _ready(workspace)
    path = _submit(seq)
    _docx(path, [f"This is a report. {QUESTION} [@S1]."])
    folder = work_dir(seq)
    draft_path = folder / "draft.json"
    sources_path = folder / "sources.json"
    assert not draft_path.exists()
    assert not sources_path.exists()

    _review(seq, "9")
    assert isinstance(load_state(seq)["eqr"]["9"].get("record_sha256"), str)
    assert len(load_state(seq)["eqr"]["9"]["record_sha256"]) == 64
    assert submit_pass_unlocked(seq)["unlocked"] is True

    draft_path.write_text('{"title": "Added"}\n', encoding="utf-8")
    locked_added_draft = submit_pass_unlocked(seq)
    assert locked_added_draft["unlocked"] is False
    assert locked_added_draft["reason"] not in {"pass", "stale"}

    draft_path.unlink()
    assert submit_pass_unlocked(seq)["unlocked"] is True

    sources_path.write_text('{"written": true, "entries": []}\n', encoding="utf-8")
    locked_added_sources = submit_pass_unlocked(seq)
    assert locked_added_sources["unlocked"] is False
    assert locked_added_sources["reason"] not in {"pass", "stale"}

    legacy_seq = _ready(workspace)
    legacy_path = _submit(legacy_seq)
    _docx(legacy_path, [f"This is a report. {QUESTION} [@S1]."])
    plant_stage9_pass(legacy_seq, legacy_path)
    assert submit_pass_unlocked(legacy_seq)["unlocked"] is True
    legacy_folder = work_dir(legacy_seq)
    (legacy_folder / "draft.json").write_text('{"title": "Legacy"}\n', encoding="utf-8")
    (legacy_folder / "sources.json").write_text('{"written": true}\n', encoding="utf-8")
    assert submit_pass_unlocked(legacy_seq)["unlocked"] is True
