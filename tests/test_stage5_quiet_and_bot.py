"""Stage 5 quiet, context, handoff, and Essay Bot."""

import json
from pathlib import Path

from helpers import (
    CLARIFY_OPEN,
    ESSAY,
    TOPIC,
    card_digest_for,
    mark_stage7_edited,
    marker_pack,
    marker_source,
    open_sequence,
    picked,
    plant_gathered_source,
    write_upload,
)

from essay_writer.install.first_run import attach_build_mcp, repo_bot_share
from essay_writer.install.first_run_mac import build_deliverable_handoff
from essay_writer.install.host_env import RESIDUALS
from essay_writer.research.research import essay_research_full, essay_research_summary
from essay_writer.stages.late_chain import STAGE6_OPEN
from essay_writer.stages.stage_launch import stage_launch
from essay_writer.stages.stage_llm import stage_settings
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.writing_basics import CHECKLISTS
from essay_writer.word.draft_length import fit_critical_reviews
from essay_writer.word.revise import essay_revise
from essay_writer.word.validate import essay_pack_validate
from essay_writer.word.word import essay_pack_render_word
from essay_writer.word.word_log import FIRST_DRAFT_READY
from essay_writer.workspace.projects import essay_project_delete

REPO = Path(__file__).resolve().parents[1]
SHARE = REPO / "docs" / "templates" / "essay-bot.share.json"


def _save_through(seq: str, stop: str) -> None:
    from essay_writer.stages.writing_basics import STAGE_ORDER

    for stage in STAGE_ORDER:
        look = f"Saved from the brief. This sentence belongs to stage {stage}."
        draft = essay_stage(seq, stage, "preview", look)
        assert draft["ok"] is True, draft
        if stage == "annotated-bibliography":
            plant_gathered_source(seq)
        if stage == "5":
            assert draft["stored"] is True, draft
            if stage == stop:
                return
            continue
        saved = essay_stage(seq, stage, "save", look, **picked(draft))
        assert saved["stored"] is True, saved
        if stage == stop:
            return


def _quiet(body: dict) -> None:
    assert body["quiet"] is True
    assert body["checklist_in_chat"] is False
    assert body["chat"] == body["next"]
    assert "Walk this Basics checklist" not in body["next"]
    assert "Walk this stage checklist" not in body["next"]
    assert "Apply every line" not in body["next"]
    assert "Essay-writer/" not in body["next"]
    assert "tracking/" not in body["next"]
    assert "tracking_path" not in body


def test_stage5_stays_quiet_until_the_word_file_exists(workspace):
    seq = open_sequence()
    _save_through(seq, "critical-review")
    draft = essay_stage(seq, "5", "preview", "The first draft can start.")
    _quiet(draft)
    assert draft["step"] == "5"
    assert draft["next"] == STAGE6_OPEN
    assert draft["stored"] is True
    assert draft["current"] == "6"
    assert "card" not in draft
    assert "Say yes" not in draft["next"]
    assert draft["rules"] == stage_settings("5", "report")["rules"]
    kept = essay_stage(seq, "5", "save", "The first draft can start.")
    assert kept["ok"] is False
    assert "versions/" not in draft["next"]


def test_word_preview_is_quiet_and_confirm_shows_the_draft(workspace):
    write_upload(workspace)
    brief = workspace / "Essay-writer" / ESSAY / "brief.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    brief.write_text("Genre: report\n", encoding="utf-8")
    seq = open_sequence()
    essay_research_summary(seq, TOPIC, "preview", [marker_source()])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [marker_source()],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    essay_pack_validate(seq, marker_pack(), "preview")
    essay_pack_validate(seq, marker_pack(), "save")
    refused_preview = essay_pack_render_word(seq, marker_pack(), "preview")
    assert refused_preview["ok"] is False
    assert refused_preview["refused"] == "stage"
    assert refused_preview["wrote"] is False
    assert refused_preview["stored"] is False

    refused_save = essay_pack_render_word(seq, marker_pack(), "save")
    assert refused_save["ok"] is False
    assert refused_save["refused"] == "stage"
    assert refused_save["wrote"] is False
    assert refused_save["stored"] is False
    assert not (
        workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output" / f"{seq}.docx"
    ).exists()

    mark_stage7_edited(seq)
    preview = essay_pack_render_word(seq, marker_pack(), "preview", stage="7")
    assert preview["ok"] is True
    assert preview["wrote"] is False

    written = essay_pack_render_word(seq, marker_pack(), "save", stage="7")
    assert written["wrote"] is True
    assert written["path"] not in written["next"]
    assert "Essay-writer/" not in written["next"]

    from essay_writer.stages.stage_state import blank_pointer
    from essay_writer.workspace.paths import work_dir

    brief.unlink()
    stage_json = work_dir(seq) / "tracking" / "stage.json"
    stage_json.write_text(json.dumps(blank_pointer(), indent=2) + "\n", encoding="utf-8")
    _save_through(seq, "critical-review")
    draft = essay_stage(seq, "5", "preview", "Kept.")
    assert draft["stored"] is True
    assert draft["current"] == "6"
    assert draft["next"] == FIRST_DRAFT_READY
    assert "card" not in draft
    assert "tracking/" not in draft["next"]


def test_revise_during_the_first_draft_is_quiet_unless_blocked(workspace):
    seq = open_sequence()
    _save_through(seq, "critical-review")
    note = essay_revise(seq, "Tighten the opening. Do not add sources.", "preview")
    _quiet(note)
    assert note["step"] == "revise"
    marked = essay_revise(seq, "Tighten the point from [@S1].", "preview")
    _quiet(marked)
    assert marked["step"] == "revise"
    blocked = essay_revise(seq, "Cite (Patel, 2019) as well.", "preview")
    assert blocked["ok"] is False
    assert blocked["refused"] == "author-year"
    assert blocked.get("quiet") is not True
    unknown = essay_revise(seq, "Cite [@S99] as well.", "preview")
    assert unknown["ok"] is False
    assert unknown["refused"] == "source-marker"
    assert unknown.get("quiet") is not True


def test_context_exhaust_trims_splits_and_reopens_without_a_silent_cut():
    short = [{"paper_id": "a", "markdown": "Smith (2020) says the strait is narrow.\n"}]
    fitted = fit_critical_reviews(short, budget=256_000)
    assert fitted["action"] == "fit"
    assert fitted["clear"] is True
    assert fitted["exhausted"] is False
    assert fitted["continue_revise"] is False
    assert fitted["silent_truncation"] is False
    assert fitted["tip"] is None

    body = "The gathered note says the corridor is narrow."
    padded = f"Critical note: grok-4.7\n{body}\n"
    trimmed = fit_critical_reviews(
        [{"paper_id": "a", "markdown": padded}],
        budget=len(body) + 1,
    )
    assert trimmed["action"] == "trim"
    assert trimmed["clear"] is True
    assert trimmed["continue_revise"] is True
    assert trimmed["silent_truncation"] is False
    assert trimmed["evidence"] == "full-markdown"
    working = trimmed["batches"][0]["working"]["a"]
    assert "Critical note: grok-4.7" not in working
    assert body in working
    assert working != padded[: len(body) + 1]

    one = "A" * 60
    two = "B" * 60
    split = fit_critical_reviews(
        [
            {"paper_id": "a", "markdown": one},
            {"paper_id": "b", "markdown": two},
        ],
        budget=80,
    )
    assert split["action"] == "split"
    assert split["clear"] is True
    assert split["continue_revise"] is True
    assert split["exhausted"] is False
    assert [batch["paper_ids"] for batch in split["batches"]] == [["a"], ["b"]]
    assert split["batches"][0]["working"]["a"] == one

    huge = "HEAD " + ("x" * 80) + " EXACT PASSAGE HERE " + ("y" * 80)
    opened = fit_critical_reviews(
        [{"paper_id": "a", "markdown": huge}],
        reopens=[{"paper_id": "a", "gap": "missing limit", "passage": "EXACT PASSAGE HERE"}],
        budget=len("EXACT PASSAGE HERE"),
    )
    assert opened["action"] == "reopen"
    assert opened["clear"] is True
    assert opened["continue_revise"] is True
    assert opened["batches"][0]["working"]["a"] == "EXACT PASSAGE HERE"
    assert opened["batches"][0]["working"]["a"] != huge[: len("EXACT PASSAGE HERE")]

    invented = fit_critical_reviews(
        [{"paper_id": "a", "markdown": huge}],
        reopens=[
            {
                "paper_id": "a",
                "gap": "missing limit",
                "passage": "A sentence that was not gathered.",
            }
        ],
        budget=40,
    )
    assert invented["exhausted"] is True
    assert invented["continue_revise"] is False
    assert invented["invent_forbid"] == "refuse"
    assert invented["silent_truncation"] is False
    assert invented["tip"]
    dumped = json.dumps(invented["batches"])
    assert "A sentence that was not gathered." not in dumped
    assert huge[:40] not in dumped

    stopped = fit_critical_reviews([{"paper_id": "a", "markdown": huge}], budget=40)
    assert stopped["exhausted"] is True
    assert stopped["continue_revise"] is False
    assert stopped["tip"]
    assert "cut off in silence" in stopped["tip"]
    assert huge[:40] not in json.dumps(stopped["batches"])

    pending = stage_launch("5")
    assert pending["context_fit"]["action"] == "pending"
    assert pending["context_fit"]["silent_truncation"] is False
    rules = pending["command"][pending["command"].index("--rules") + 1]
    assert "Chat for this step stays quiet." in rules
    assert "drop only a repeated model line" in rules
    assert CHECKLISTS["5"][-1] in stage_settings("5")["rules"]


def _confirm_stage_deliverables(workspace, seq: str) -> None:
    """4a and 4b files come from confirm. Handoff does not write them."""
    journal = (
        "Smith, J. (2020) Chokepoints and crude. Maritime Policy 12(3) pp. 4-9. doi:10.1000/strait\n"
        "The Strait handles a large share of flows.\n"
        "The authors confirm the limit in the gathered file.\n"
    )
    annotation = (
        "Smith (2020) measured chokepoint risk on one corridor. "
        "The paper found that the strait carries a large share of flows. "
        "That finding helps this assignment on how a firm should manage the corridor."
    )
    review = (
        "Smith (2020) argues the corridor is narrow. The authors confirm the limit. "
        'The paper says "The Strait handles a large share of flows."'
    )
    write_upload(workspace, text=journal)
    row = marker_source()
    row["annotation"] = annotation
    draft = essay_research_summary(seq, TOPIC, "preview", [row])
    assert draft["ok"] is True, draft
    saved = essay_research_summary(
        seq, TOPIC, "save", [row], previewFingerprint=card_digest_for(seq, "essay_research_summary")
    )
    assert saved["stored"] is True, saved
    reviews = [{"paper_id": "src-1", "markdown": review}]
    full_draft = essay_research_full(
        seq, TOPIC, "preview", [marker_source()], clarify_context=CLARIFY_OPEN, reviews=reviews
    )
    assert full_draft["ok"] is True, full_draft
    full = essay_research_full(
        seq,
        TOPIC,
        "save",
        [marker_source()],
        clarify_context=CLARIFY_OPEN,
        reviews=reviews,
        previewFingerprint=card_digest_for(seq, "essay_research_full"),
    )
    assert full["stored"] is True, full


def test_handoff_wires_4a_and_4b_deliverables(workspace, tmp_path):
    seq = open_sequence()
    _confirm_stage_deliverables(workspace, seq)
    mac = tmp_path / "mac"
    folder = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output"
    before = {
        name: (folder / name).read_bytes()
        for name in (
            "annotation.docx",
            "download-list.docx",
            "papers.zip",
            "critical-reviews.zip",
        )
    }
    copied = build_deliverable_handoff(folder, mac_dir=mac)
    assert copied["handoff"] == "stage-deliverables"
    assert copied["deliverables"] == [
        "annotation.docx",
        "download-list.docx",
        "papers.zip",
        "critical-reviews.zip",
    ]
    assert "deliverable-packing" not in copied["residual_ids"]
    for name in copied["deliverables"]:
        assert (folder / name).read_bytes() == before[name]
        assert (mac / name).read_bytes() == before[name]

    ad_hoc = tmp_path / "loose"
    ad_hoc.mkdir()
    (ad_hoc / "essay.docx").write_bytes(b"word-bytes")
    loose = build_deliverable_handoff(ad_hoc, mac_dir=mac)
    assert loose["handoff"] == "copy_deliverable_to_mac"
    assert "deliverable-packing" in loose["residual_ids"]
    assert RESIDUALS["deliverable-packing"] in loose["residual"]


def test_bot_share_json_and_delete_lists(workspace, tmp_path):
    share = repo_bot_share()
    assert "host_note" in share
    assert "CreateBotShareJson" not in json.dumps(share)
    assert share["switched_on"] is True
    assert share["mcpServers"]["essay-writer"]["command"] == "essay-writer"
    assert share["mcpServers"]["essay-writer"]["args"] == []
    assert share["delete"]["tool"] == "essay_project_delete"
    assert share["delete"]["skip_computer_list"] is False
    assert "consensus.app" not in json.dumps(share)
    assert "unpaywall.org" not in json.dumps(share)
    on_disk = json.loads(SHARE.read_text(encoding="utf-8"))
    assert on_disk == share

    project = tmp_path / "proj"
    project.mkdir()
    attached = attach_build_mcp(
        project, include_user=False, enable=lambda name: {"identifier": name}
    )
    written = json.loads(Path(attached["bot_share"]).read_text(encoding="utf-8"))
    assert "CreateBotShareJson" not in json.dumps(written)
    assert written["mcpServers"]["essay-writer"]["args"] == []
    assert (project / ".grok" / "essay-bot.share.json").is_file()

    bot = (REPO / "docs" / "templates" / "bot.md").read_text(encoding="utf-8")
    assert "switched on" in bot.casefold()
    assert "not switched on" not in bot.casefold()
    assert "computer_list" in bot
    assert "essay_project_delete" in bot

    from essay_writer.workspace.projects import essay_sequence_new

    ver_prev = essay_sequence_new(ESSAY, "preview")
    essay_sequence_new(ESSAY, "save", previewFingerprint=ver_prev["previewFingerprint"])
    draft = essay_project_delete(ESSAY, "preview")
    assert draft["computer_list"] == []
    assert draft["guessed"] is False
    assert draft["workspace_list"]
    assert "Copies on your computer stay." in draft["next"]
    assert "Open the Confirm card" in draft["next"]
    assert "Computer list:" not in draft["next"]
    assert "will be removed" not in draft["next"]
    assert "Documents" not in draft["next"]

    missing = essay_project_delete(ESSAY, "preview", where="local")
    assert missing["computer_list"] == []
    assert missing["guessed"] is False
    assert missing["needs_local_paths"] is True
