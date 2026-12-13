import json

from helpers import (
    ESSAY,
    TOPIC,
    card_digest_for,
    mark_stage7_edited,
    marker_pack,
    marker_source,
    write_upload,
)

from essay_writer.research.research import essay_research_summary
from essay_writer.word.validate import essay_pack_validate
from essay_writer.word.word import essay_pack_render_word
from essay_writer.workspace.files import essay_originals
from essay_writer.workspace.projects import essay_project_archive, essay_sequence_new


def test_work_follows_the_sequence_and_uploads_stay_shared(workspace):
    draft = essay_sequence_new(ESSAY, "preview")
    assert draft["wrote"] is False
    opened = essay_sequence_new(ESSAY, "save", previewFingerprint=draft["previewFingerprint"])
    sequence_id = opened["version_id"]
    brief = workspace / "Essay-writer" / ESSAY / "brief.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    brief.write_text("Genre: report\n", encoding="utf-8")
    write_upload(workspace)
    listed = essay_originals(sequence_id, "list")
    assert listed["uploads"][0]["locator"] == f"uploads/{ESSAY}/smith.md"
    missing = essay_research_summary(f"{ESSAY}-9", TOPIC, "preview", [marker_source()])
    assert missing["ok"] is False

    assert essay_research_summary(sequence_id, TOPIC, "preview", [marker_source()])["ok"] is True
    assert (
        essay_research_summary(
            sequence_id,
            TOPIC,
            "save",
            [marker_source()],
            previewFingerprint=card_digest_for(sequence_id, "essay_research_summary"),
        )["stored"]
        is True
    )
    state_path = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert state["sequence_id"] == sequence_id
    assert state["research"]["summary"]["topic"] == TOPIC
    assert not (workspace / "Essay-writer" / ESSAY / "state.json").exists()

    assert essay_pack_validate(sequence_id, marker_pack(), "preview")["passed"] is True
    assert essay_pack_validate(sequence_id, marker_pack(), "save")["recorded_pass"] is True
    mark_stage7_edited(sequence_id)
    assert (
        essay_pack_render_word(sequence_id, marker_pack(), "preview", stage="7")["wrote"] is False
    )
    written = essay_pack_render_word(sequence_id, marker_pack(), "save", stage="7")
    assert written["wrote"] is True
    assert written["path"] == f"Essay-writer/{ESSAY}/versions/1/output/{sequence_id}.docx"
    assert (workspace / written["path"]).is_file()
    assert not (workspace / "Essay-writer" / ESSAY / "output" / f"{ESSAY}.docx").exists()

    child_prev = essay_sequence_new(ESSAY, "preview")
    assert child_prev["ok"] is True
    child_id = essay_sequence_new(
        ESSAY, "save", previewFingerprint=child_prev["previewFingerprint"]
    )["version_id"]
    child_topic = TOPIC + " for the next sequence"
    assert essay_research_summary(child_id, child_topic, "preview", [marker_source()])["ok"] is True
    assert (
        essay_research_summary(
            child_id,
            child_topic,
            "save",
            [marker_source()],
            previewFingerprint=card_digest_for(child_id, "essay_research_summary"),
        )["stored"]
        is True
    )
    parent = json.loads(state_path.read_text(encoding="utf-8"))
    child = json.loads(
        (workspace / "Essay-writer" / ESSAY / "versions" / "2" / "state.json").read_text(
            encoding="utf-8"
        )
    )
    assert parent["research"]["summary"]["topic"] == TOPIC
    assert child["research"]["summary"]["topic"] == child_topic
    assert child["branched_from"] == sequence_id


def test_archived_sequence_refuses_further_work(workspace):
    draft = essay_sequence_new(ESSAY, "preview")
    sequence_id = essay_sequence_new(ESSAY, "save", previewFingerprint=draft["previewFingerprint"])[
        "version_id"
    ]
    assert draft["version_id"] == sequence_id
    essay_project_archive(ESSAY, "preview")
    essay_project_archive(ESSAY, "save")
    refused = essay_originals(sequence_id, "list")
    assert refused["ok"] is False
