"""Deep tool_reply module: writer mode, Reviewer Seat mode, intake image layering, and refusal next invariant."""

from __future__ import annotations

from pathlib import Path

import pytest
from helpers import open_sequence, plant_saved_draft
from mcp.server.mcpserver.utilities.types import Image

from essay_writer.server import build_review_server, build_server, mount_handler
from essay_writer.tool_reply import (
    _CURTAIN_FALLBACK,
    REFUSAL_NEXT_FALLBACK,
    ensure_refusal_next,
    hide_curtain,
    invoke_tool,
    mount_tool,
)
from essay_writer.workspace.confirm import PERSON_BLOCK
from essay_writer.workspace.paths import work_dir
from essay_writer.workspace.state import DamagedState

_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR"
    b"\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00"
    b"\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00"
    b"\x18\xdd\x8d\xb0"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


def test_defensive_refusal_next_fallback_writer_and_reviewer(workspace: Path) -> None:
    del workspace

    def bare_refusal() -> dict[str, object]:
        return {"ok": False, "refused": "test-code", "reason": "no-findings-note"}

    def reason_refusal() -> dict[str, object]:
        return {
            "ok": False,
            "refused": "test-code",
            "reason": "Choose an open essay before continuing.",
            "next": "   ",
        }

    def explicit_refusal() -> dict[str, object]:
        return {
            "ok": False,
            "refused": "test-code",
            "reason": "Something failed.",
            "next": "Try the step again with a valid module code.",
        }

    for mode in ("writer", "reviewer"):
        bare = invoke_tool("essay_test", bare_refusal, {}, mode=mode)
        assert bare["ok"] is False
        assert bare["next"] == REFUSAL_NEXT_FALLBACK
        assert isinstance(bare["next"], str) and bare["next"].strip()

        from_reason = invoke_tool("essay_test", reason_refusal, {}, mode=mode)
        assert from_reason["next"] == "Choose an open essay before continuing."

        kept = invoke_tool("essay_test", explicit_refusal, {}, mode=mode)
        assert kept["next"] == "Try the step again with a valid module code."

    ok_reply = ensure_refusal_next({"ok": True})
    assert "next" not in ok_reply


def test_reviewer_mode_enforces_damage_refusal_curtain_and_no_writer_nudges(
    workspace: Path,
) -> None:
    seq = open_sequence()
    plant_saved_draft(seq, "This is a saved first draft paragraph for independent review.")
    state_path = work_dir(seq) / "state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text("{corrupt json", encoding="utf-8")

    reviewer = build_review_server()
    mounted_review = reviewer._tool_manager._tools["essay_review"].fn
    damaged = mounted_review(seq, "6", "PASS", "preview")
    assert damaged["ok"] is False
    assert damaged["refused"] == "state"
    assert isinstance(damaged.get("next"), str) and damaged["next"].strip()
    assert "heading" not in damaged

    def raising_review(essay_id: str) -> dict[str, object]:
        del essay_id
        raise DamagedState()

    caught = mount_tool("essay_review", raising_review, mode="reviewer")(essay_id=seq)
    assert caught["ok"] is False
    assert caught["refused"] == "state"
    assert isinstance(caught.get("next"), str) and caught["next"].strip()
    assert "heading" not in caught

    def leaky_review(essay_id: str) -> dict[str, object]:
        return {
            "ok": True,
            "essay_id": essay_id,
            "stage": "6",
            "stored": True,
            "step": "save",
            "mid_office_launch": {"command": ["grok", "--model", "grok-4.7"]},
            "reason": "The Reviewer ran agent --model grok-4.7 on cli-prompt.",
            "next": "launching cursor cli via agent-cli.log",
            "status": ["mid-office path /Users/alice/Essay-writer/MOD1004AA"],
        }

    wrapped = mount_tool("essay_review", leaky_review, mode="reviewer")
    spoken = wrapped(essay_id=seq)
    assert "mid_office_launch" not in spoken
    assert "heading" not in spoken
    assert "cli-prompt" not in spoken["reason"]
    assert "cursor" not in spoken["next"].casefold()
    assert "agent-cli" not in spoken["next"]
    assert all("mid-office" not in line.casefold() for line in spoken["status"])


def test_writer_mode_layers_intake_image_outside_shaped_dict(workspace: Path) -> None:
    loose = workspace / "loose"
    loose.mkdir(parents=True, exist_ok=True)
    (loose / "brief.png").write_bytes(_PNG)

    mounted = mount_handler("essay_intake")
    result = mounted("brief.png", "preview")
    assert isinstance(result, list) and len(result) == 2
    body, image = result
    assert isinstance(body, dict)
    assert isinstance(image, Image)
    assert "show_image" not in body
    assert body["needs_reading"] is True
    assert "heading" not in body

    # Mounted refusal on essay_intake also carries a non-empty plain-English next.
    refused = mounted("missing-file.pdf", "preview")
    assert isinstance(refused, dict)
    assert refused["ok"] is False
    assert isinstance(refused.get("next"), str) and refused["next"].strip()

    # build_server mounts all writer doors through tool_reply cleanly.
    server = build_server()
    assert "essay_intake" in server._tool_manager._tools


@pytest.mark.parametrize(
    "text",
    [
        PERSON_BLOCK,
        f"The first Word file is waiting on the reviewer. {PERSON_BLOCK}",
        "The writer can revise this draft before saving.",
        "Only the reviewer can clear this step.",
        "A researcher reported this finding in 2022.",
    ],
)
def test_hide_curtain_preserves_lowercase_role_prose(text: str) -> None:
    assert hide_curtain(text) == text


def test_writer_refusal_carrying_person_block_is_not_swallowed(workspace: Path) -> None:
    del workspace
    expected_next = f"The first Word file is waiting on the reviewer. {PERSON_BLOCK}"

    def blocked_review() -> dict[str, object]:
        return {
            "ok": False,
            "refused": "person-only",
            "reason": PERSON_BLOCK,
            "next": expected_next,
        }

    reply = invoke_tool("essay_test", blocked_review, {}, mode="writer")
    assert reply["ok"] is False
    assert reply["reason"] == PERSON_BLOCK
    assert reply["next"] == expected_next


@pytest.mark.parametrize(
    "text",
    [
        "The Researcher is checking sources.",
        "The Writer saved the draft.",
        "The Reviewer returned a verdict.",
        "Waiting on EQR before Word.",
        "Waiting on eqr before Word.",
        "Waiting on Eqr before Word.",
        "The mid-office process finished.",
        "The front-office sent a card.",
        "See cli-prompt for details.",
        "Check agent-cli.log for the trace.",
        "Saved under 5-draft-scratch.",
        "Progress written to status-run.txt.",
        "launching cursor cli now.",
        "Use cursor cli to continue.",
        "Run agent --model grok-4.7.",
        "Pass --model to override.",
        "Payload mid_office_launch attached.",
        "Check Essay-writer/MOD1004AA.",
        "Saved in uploads/brief.pdf.",
        "Updated tracking/state.json.",
        "Found in sequences/MOD1004AA.",
    ],
)
def test_hide_curtain_masks_title_case_roles_and_machinery(text: str) -> None:
    assert hide_curtain(text) == _CURTAIN_FALLBACK


def test_hide_curtain_exempts_essay_writer_and_scrubs_nested_speech_fields(
    workspace: Path,
) -> None:
    """Essay Writer brand text passes hide_curtain, while nested reply fields are scrubbed."""
    del workspace
    brand = "That zip is not an Essay Writer sequence handoff archive."
    assert hide_curtain(brand) == brand
    assert hide_curtain("The Writer saved the draft.") == _CURTAIN_FALLBACK

    def leaky_nested() -> dict[str, object]:
        return {
            "ok": True,
            "questions": [
                "Plain student question?",
                "Check with the Reviewer before saving.",
            ],
            "card": {"kind": "confirm", "text": "Confirmed by the Researcher in mid-office."},
            "encourage": {
                "speech": "Ask the Writer about cli-prompt.",
                "ask": {"speech": "Waiting on EQR in uploads/brief.pdf."},
            },
            "rows": [
                {"id": "1", "next": "Safe row text."},
                {"id": "2", "next": "Check tracking/state.json for Reviewer output."},
            ],
            "roll_forward_next": "Run agent --model grok-4.7 to continue.",
        }

    reply = invoke_tool("essay_test", leaky_nested, {}, mode="reviewer")
    assert reply["questions"] == ["Plain student question?", _CURTAIN_FALLBACK]
    assert reply["card"]["text"] == _CURTAIN_FALLBACK
    assert reply["encourage"]["speech"] == _CURTAIN_FALLBACK
    assert reply["encourage"]["ask"]["speech"] == _CURTAIN_FALLBACK
    assert reply["rows"][0]["next"] == "Safe row text."
    assert reply["rows"][1]["next"] == _CURTAIN_FALLBACK
    assert reply["roll_forward_next"] == _CURTAIN_FALLBACK


def test_live_stage6_review_preview_not_swallowed_and_refusals_and_state_lock(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Live Stage 6 review preview survives hide_curtain, dead-end refusals are fixed, and saves lock state.json."""
    from contextlib import contextmanager

    from essay_writer.word import review
    from essay_writer.workspace.paths import essay_dir

    seq = open_sequence()
    brief = essay_dir(seq) / "brief.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    brief.write_text(
        "Question: How do municipal parks cool urban heat islands?\n", encoding="utf-8"
    )
    draft = (
        "Municipal parks cool urban heat islands through tree canopy shade and evapotranspiration. "
        "Measured street temperatures drop during summer afternoons near green corridors."
    )
    plant_saved_draft(seq, draft)

    reviewer = build_review_server()
    mounted_review = reviewer._tool_manager._tools["essay_review"].fn

    # Stage 6 preview without Word file must NOT be swallowed by hide_curtain().
    preview = mounted_review(seq, "6", "PASS", "preview")
    assert preview["ok"] is True, preview
    assert preview["next"] != _CURTAIN_FALLBACK
    assert "Independent review only." in preview["next"]
    assert "The finished Word file is not saved yet." in preview["next"]
    assert "Say yes to record" in preview["next"]

    # Stage 9 refusal without Word file has actionable next text.
    stage9_refusal = mounted_review(seq, "9", "PASS", "preview")
    assert stage9_refusal["ok"] is False
    assert (
        stage9_refusal["next"]
        == "Save the Word file with citations first, then run the independent review again."
    )

    # Stage 6 unanswered-question refusal has clear reason and actionable next text.
    other = open_sequence("MOD2004BB")
    other_brief = essay_dir(other) / "brief.md"
    other_brief.parent.mkdir(parents=True, exist_ok=True)
    other_brief.write_text("Question: Why do ports congest?\n", encoding="utf-8")
    plant_saved_draft(other, "Unrelated weather notes.")
    stage6_refusal = mounted_review(other, "6", "PASS", "preview")
    assert stage6_refusal["ok"] is False
    assert (
        stage6_refusal["reason"]
        == "Only a draft that answers the assignment question can pass this check. Nothing was recorded."
    )
    assert (
        stage6_refusal["next"]
        == "Revise the draft so it directly answers the assignment question, then run the independent review again."
    )

    # _store_review_record acquires state_lock(essay_id).
    locked_ids: list[str] = []
    real_lock = review.state_lock

    @contextmanager
    def _spy_lock(eid: str):
        locked_ids.append(eid)
        with real_lock(eid):
            yield

    monkeypatch.setattr(review, "state_lock", _spy_lock)
    review._store_review_record(
        essay_id=seq,
        stage="6",
        verdict="PASS",
        opened={"opened": False, "places": []},  # type: ignore[arg-type]
        findings="All checks pass.",
        findings_file={"place": ""},
        draft_text=draft,
        record_sha256="",
        top_band=None,
    )
    assert locked_ids == [seq]
